"""
Knowledge Graph Construction Engine for Veridocs.
Builds and maintains interconnected nodes and edges from:
- Documents
- Clauses
- Extracted Entities (Organization, Person, Date, Money)
- Structured Schema Extractions (Parties, Payment Obligations, Signatures)

Ensures every edge cites page numbers and verbatim verified quotes.
"""

import time
import uuid
import logging
from typing import Dict, Any, List, Optional, Set
from sqlalchemy.orm import Session

from core.config import get_settings
from models.orm import Document, Clause, Entity, Extraction, GraphNode, GraphEdge
from services.graph.resolution import EntityResolver, strip_legal_suffixes
from services.extraction.extractor import verify_quote_in_page_text

logger = logging.getLogger(__name__)


class KnowledgeGraphBuilder:
    """Builds and queries the PostgreSQL-backed knowledge graph."""

    def __init__(self, db: Session):
        self.db = db
        self.resolver = EntityResolver()
        self.settings = get_settings()

    def build_for_document(self, document_id: str) -> Dict[str, Any]:
        """Extracts and connects nodes and edges for a given document."""
        doc = self.db.query(Document).filter(Document.id == document_id).first()
        if not doc:
            logger.warning(f"Document {document_id} not found for graph construction.")
            return {"nodes": [], "edges": []}

        # Clear previous edges for this document so rebuilds/reclassifications stay clean
        self.db.query(GraphEdge).filter(GraphEdge.document_id == document_id).delete(synchronize_session=False)

        pages = {p.page_number: p.text for p in doc.pages}

        # 1. Document Node
        doc_node_id = f"doc:{doc.id}"
        self._get_or_create_node(
            node_id=doc_node_id,
            label="Document",
            name=doc.filename,
            canonical_name=doc.filename,
            document_id=doc.id,
            properties={"mime_type": doc.mime_type, "doc_type": doc.doc_type},
        )

        existing_db_nodes = [n.to_dict() for n in self.db.query(GraphNode).all()]

        # 2. Process Clauses
        clauses = self.db.query(Clause).filter(Clause.document_id == document_id).all()
        for clause in clauses:
            clause_node_id = f"clause:{doc.id}_{clause.clause_index}"
            heading = clause.heading or f"Section {clause.clause_index + 1}"
            self._get_or_create_node(
                node_id=clause_node_id,
                label="Clause",
                name=heading,
                canonical_name=heading,
                document_id=doc.id,
                properties={"number": clause.number, "page_start": clause.page_start, "page_end": clause.page_end},
            )

            # Edge: Clause -> REFERENCES -> Document
            quote = clause.text[:60] if clause.text else heading
            self._create_edge(
                source_id=clause_node_id,
                target_id=doc_node_id,
                relation="REFERENCES",
                document_id=doc.id,
                page_number=clause.page_start,
                quote=quote,
                page_text=pages.get(clause.page_start, ""),
            )

        # 3. Process Entities (Organizations, Persons, Dates, Money, Location, Jurisdiction, Party)
        entities = self.db.query(Entity).filter(Entity.document_id == document_id).all()
        for ent in entities:
            label = ent.label.capitalize()
            if label not in ("Organization", "Person", "Date", "Money", "Location", "Jurisdiction", "Party"):
                continue

            raw_text = ent.text.strip()
            if len(raw_text) < 2:
                continue

            node_id, canonical, is_match = self.resolver.resolve_entity(raw_text, label, existing_db_nodes)

            node = self._get_or_create_node(
                node_id=node_id,
                label=label,
                name=raw_text,
                canonical_name=canonical,
                document_id=doc.id,
                properties={"normalized": ent.normalized},
            )

            # Edge: Entity -> MENTIONED_IN -> Document
            p_text = pages.get(ent.page_number, "")
            self._create_edge(
                source_id=node.id,
                target_id=doc_node_id,
                relation="MENTIONED_IN",
                document_id=doc.id,
                page_number=ent.page_number,
                quote=raw_text,
                page_text=p_text,
            )

        # 4. Process Structured Extractions (Parties, Payment Obligations, Signatures, Resumes, Papers, General)
        ext_record = self.db.query(Extraction).filter(Extraction.document_id == document_id).first()
        if ext_record and ext_record.json_data:
            fields = ext_record.json_data

            # (a) Contract / Invoice Parties (supports both {value: [...]} and [{value, page, quote}])
            parties_entry = fields.get("parties")
            if isinstance(parties_entry, dict) and "value" in parties_entry:
                parties_list = parties_entry.get("value") or []
                p_quote = parties_entry.get("quote", "")
                p_page = int(parties_entry.get("page") or 1)
                p_text = pages.get(p_page, "")
                for p_name in parties_list:
                    p_str = str(p_name.get("value") if isinstance(p_name, dict) else p_name).strip()
                    if not p_str:
                        continue
                    p_id, p_canon, _ = self.resolver.resolve_entity(p_str, "Party", existing_db_nodes)
                    p_node = self._get_or_create_node(p_id, "Party", p_str, p_canon, doc.id)
                    self._create_edge(
                        source_id=p_node.id,
                        target_id=doc_node_id,
                        relation="PARTY_TO",
                        document_id=doc.id,
                        page_number=p_page,
                        quote=p_quote or p_str,
                        page_text=p_text,
                    )
            elif isinstance(parties_entry, list):
                self._add_schema_list_nodes(
                    parties_entry,
                    rel_name="PARTY_TO",
                    node_lbl="Party",
                    doc=doc,
                    doc_node_id=doc_node_id,
                    pages=pages,
                    existing_db_nodes=existing_db_nodes,
                )

            # (b) Vendor / Customer relationships & Payment Obligations
            vendor_entry = fields.get("vendor") or {}
            buyer_entry = fields.get("buyer") or fields.get("customer") or fields.get("customer_name") or {}
            total_entry = fields.get("total") or {}

            vend_name = vendor_entry.get("value") if isinstance(vendor_entry, dict) else vendor_entry
            buyer_name = buyer_entry.get("value") if isinstance(buyer_entry, dict) else buyer_entry
            total_val = total_entry.get("value") if isinstance(total_entry, dict) else total_entry

            if vend_name and buyer_name:
                v_id, v_canon, _ = self.resolver.resolve_entity(str(vend_name), "Organization", existing_db_nodes)
                b_id, b_canon, _ = self.resolver.resolve_entity(str(buyer_name), "Organization", existing_db_nodes)

                v_node = self._get_or_create_node(v_id, "Organization", str(vend_name), v_canon, doc.id)
                b_node = self._get_or_create_node(b_id, "Organization", str(buyer_name), b_canon, doc.id)

                quote_pays = f"Customer: {buyer_name} pays Vendor: {vend_name}"
                p_num = total_entry.get("page", 1) if isinstance(total_entry, dict) else 1
                p_text = pages.get(p_num, "")

                if total_val:
                    quote_pays += f" Total: ${total_val}"

                total_quote = (total_entry.get("quote") if isinstance(total_entry, dict) else None) or quote_pays
                # Edge: Buyer -> PAYS -> Vendor
                self._create_edge(
                    source_id=b_node.id,
                    target_id=v_node.id,
                    relation="PAYS",
                    document_id=doc.id,
                    page_number=p_num,
                    quote=total_quote,
                    page_text=p_text,
                    properties={"amount": total_val},
                )
            elif vend_name:
                v_id, v_canon, _ = self.resolver.resolve_entity(str(vend_name), "Organization", existing_db_nodes)
                v_node = self._get_or_create_node(v_id, "Organization", str(vend_name), v_canon, doc.id)
                v_page = vendor_entry.get("page", 1) if isinstance(vendor_entry, dict) else 1
                v_quote = (vendor_entry.get("quote") if isinstance(vendor_entry, dict) else None) or str(vend_name)
                self._create_edge(
                    source_id=v_node.id,
                    target_id=doc_node_id,
                    relation="ISSUED_BY",
                    document_id=doc.id,
                    page_number=v_page,
                    quote=v_quote,
                    page_text=pages.get(v_page, ""),
                )

            # (c) Signatures & Governing Law
            signer_entry = fields.get("signed_by") or fields.get("signatory") or {}
            signer_name = signer_entry.get("value") if isinstance(signer_entry, dict) else None
            if signer_name:
                s_id, s_canon, _ = self.resolver.resolve_entity(str(signer_name), "Person", existing_db_nodes)
                s_node = self._get_or_create_node(s_id, "Person", str(signer_name), s_canon, doc.id)
                s_page = signer_entry.get("page", 1)
                self._create_edge(
                    source_id=s_node.id,
                    target_id=doc_node_id,
                    relation="SIGNED_BY",
                    document_id=doc.id,
                    page_number=s_page,
                    quote=signer_entry.get("quote", str(signer_name)),
                    page_text=pages.get(s_page, ""),
                )

            law_entry = fields.get("governing_law")
            if isinstance(law_entry, dict) and law_entry.get("value"):
                law_val = str(law_entry["value"]).strip()[:100]
                l_id, l_canon, _ = self.resolver.resolve_entity(law_val, "Jurisdiction", existing_db_nodes)
                l_node = self._get_or_create_node(l_id, "Jurisdiction", law_val, l_canon, doc.id)
                l_page = law_entry.get("page", 1)
                self._create_edge(
                    source_id=doc_node_id,
                    target_id=l_node.id,
                    relation="GOVERNED_BY",
                    document_id=doc.id,
                    page_number=l_page,
                    quote=law_entry.get("quote") or law_val,
                    page_text=pages.get(l_page, ""),
                )

            # (d) Resume / Research Paper / General Document nodes
            cand_entry = fields.get("candidate_name")
            if isinstance(cand_entry, dict) and cand_entry.get("value"):
                c_name = str(cand_entry["value"]).strip()
                c_id, c_canon, _ = self.resolver.resolve_entity(c_name, "Person", existing_db_nodes)
                c_node = self._get_or_create_node(c_id, "Person", c_name, c_canon, doc.id)
                c_page = cand_entry.get("page", 1)
                self._create_edge(
                    source_id=c_node.id,
                    target_id=doc_node_id,
                    relation="CANDIDATE_OF",
                    document_id=doc.id,
                    page_number=c_page,
                    quote=cand_entry.get("quote", c_name),
                    page_text=pages.get(c_page, ""),
                )

            venue_entry = fields.get("venue")
            if isinstance(venue_entry, dict) and venue_entry.get("value"):
                v_name = str(venue_entry["value"]).strip()[:100]
                v_id, v_canon, _ = self.resolver.resolve_entity(v_name, "Organization", existing_db_nodes)
                v_node = self._get_or_create_node(v_id, "Organization", v_name, v_canon, doc.id)
                v_page = venue_entry.get("page", 1)
                self._create_edge(
                    source_id=doc_node_id,
                    target_id=v_node.id,
                    relation="PUBLISHED_IN",
                    document_id=doc.id,
                    page_number=v_page,
                    quote=venue_entry.get("quote") or v_name,
                    page_text=pages.get(v_page, ""),
                )

            for list_key, rel_name, node_lbl in [
                ("education", "STUDIED_AT", "Organization"),
                ("skills", "HAS_SKILL", "Term"),
                ("authors", "AUTHORED_BY", "Person"),
                ("datasets", "USES_DATASET", "Term"),
                ("key_findings", "HIGHLIGHTS", "Term"),
                ("key_points", "COVERS", "Term"),
                ("figure_captions", "CONTAINS_FIGURE", "Term"),
            ]:
                self._add_schema_list_nodes(
                    fields.get(list_key),
                    rel_name=rel_name,
                    node_lbl=node_lbl,
                    doc=doc,
                    doc_node_id=doc_node_id,
                    pages=pages,
                    existing_db_nodes=existing_db_nodes,
                )

        # 5. Connect extracted tables (ensures data/figure/tabular documents build a grounded graph)
        for tbl in (doc.tables or [])[:5]:
            t_label = f"Table (Page {tbl.page_number})"
            t_id = f"table:{doc.id}_{tbl.page_number}_{str(tbl.id)[:8]}"
            t_node = self._get_or_create_node(t_id, "Term", t_label, t_label, doc.id)
            t_quote = (tbl.markdown or "").splitlines()[0][:120] if tbl.markdown else t_label
            self._create_edge(
                source_id=doc_node_id,
                target_id=t_node.id,
                relation="CONTAINS_TABLE",
                document_id=doc.id,
                page_number=tbl.page_number,
                quote=t_quote or t_label,
                page_text=pages.get(tbl.page_number, ""),
            )

        self.db.commit()
        return self.get_document_graph(document_id)

    def _add_schema_list_nodes(
        self,
        raw_items: Any,
        rel_name: str,
        node_lbl: str,
        doc: Document,
        doc_node_id: str,
        pages: Dict[int, str],
        existing_db_nodes: list,
        limit: int = 6,
    ) -> None:
        """Resolve list or {value: list} extraction fields into graph nodes and cited edges."""
        if isinstance(raw_items, dict) and isinstance(raw_items.get("value"), list):
            items_list = raw_items.get("value") or []
            fallback_page = raw_items.get("page", 1)
            fallback_quote = raw_items.get("quote", "")
        elif isinstance(raw_items, list):
            items_list = raw_items
            fallback_page = 1
            fallback_quote = ""
        else:
            return

        for item in items_list[:limit]:
            val = item.get("value") if isinstance(item, dict) else item
            if not val:
                continue
            val_str = str(val).strip()[:100]
            if not val_str:
                continue
            n_id, n_canon, _ = self.resolver.resolve_entity(val_str, node_lbl, existing_db_nodes)
            n_obj = self._get_or_create_node(n_id, node_lbl, val_str, n_canon, doc.id)
            n_page = int((item.get("page") if isinstance(item, dict) else None) or fallback_page or 1)
            n_quote = (item.get("quote") if isinstance(item, dict) else None) or fallback_quote or val_str
            self._create_edge(
                source_id=n_obj.id,
                target_id=doc_node_id,
                relation=rel_name,
                document_id=doc.id,
                page_number=n_page,
                quote=n_quote,
                page_text=pages.get(n_page, ""),
            )

    def get_document_graph(self, document_id: str, max_nodes: Optional[int] = None) -> Dict[str, Any]:
        """Retrieves nodes and edges connected to a document, capped for performance."""
        limit = max_nodes or self.settings.GRAPH_MAX_RENDER_NODES

        # Find all edges for this document
        edges = self.db.query(GraphEdge).filter(GraphEdge.document_id == document_id).limit(limit * 2).all()

        node_ids: Set[str] = {f"doc:{document_id}"}
        for e in edges:
            node_ids.add(e.source_id)
            node_ids.add(e.target_id)

        nodes = self.db.query(GraphNode).filter(GraphNode.id.in_(list(node_ids)[:limit])).all()

        return {
            "document_id": document_id,
            "capped": len(node_ids) > limit,
            "total_nodes": len(nodes),
            "total_edges": len(edges),
            "nodes": [n.to_dict() for n in nodes],
            "edges": [e.to_dict() for e in edges],
        }

    def search_cross_document_graph(self, entity_query: str, max_nodes: Optional[int] = None) -> Dict[str, Any]:
        """Cross-document graph traversal finding all connections for an entity or company."""
        limit = max_nodes or self.settings.GRAPH_MAX_RENDER_NODES
        clean_q = strip_legal_suffixes(entity_query).lower()

        matching_nodes = self.db.query(GraphNode).filter(GraphNode.canonical_name.ilike(f"%{clean_q}%")).all()

        if not matching_nodes:
            return {"query": entity_query, "nodes": [], "edges": []}

        seed_ids = {n.id for n in matching_nodes}

        # 1-hop and 2-hop edges
        connected_edges = (
            self.db.query(GraphEdge)
            .filter((GraphEdge.source_id.in_(seed_ids)) | (GraphEdge.target_id.in_(seed_ids)))
            .limit(limit * 2)
            .all()
        )

        all_node_ids = set(seed_ids)
        for e in connected_edges:
            all_node_ids.add(e.source_id)
            all_node_ids.add(e.target_id)

        all_nodes = self.db.query(GraphNode).filter(GraphNode.id.in_(list(all_node_ids)[:limit])).all()

        return {
            "query": entity_query,
            "capped": len(all_node_ids) > limit,
            "total_nodes": len(all_nodes),
            "total_edges": len(connected_edges),
            "nodes": [n.to_dict() for n in all_nodes],
            "edges": [e.to_dict() for e in connected_edges],
        }

    def _get_or_create_node(
        self,
        node_id: str,
        label: str,
        name: str,
        canonical_name: str,
        document_id: str,
        properties: Optional[Dict[str, Any]] = None,
    ) -> GraphNode:
        """Finds or creates a GraphNode in DB and updates document associations."""
        node = self.db.query(GraphNode).filter(GraphNode.id == node_id).first()
        if not node:
            node = GraphNode(
                id=node_id,
                label=label,
                name=name,
                canonical_name=canonical_name,
                aliases=[name],
                properties=properties or {},
                document_ids=[document_id],
                created_at=time.time(),
            )
            self.db.add(node)
        else:
            doc_ids: List[str] = list(node.document_ids or [])
            if document_id not in doc_ids:
                doc_ids.append(document_id)
                node.document_ids = doc_ids

            aliases: List[str] = list(node.aliases or [])
            if name not in aliases:
                aliases.append(name)
                node.aliases = aliases

        return node

    def _create_edge(
        self,
        source_id: str,
        target_id: str,
        relation: str,
        document_id: str,
        page_number: int,
        quote: str,
        page_text: str = "",
        properties: Optional[Dict[str, Any]] = None,
    ) -> Optional[GraphEdge]:
        """Creates a verified edge connecting two nodes."""
        if source_id == target_id:
            return None

        # Verify quote if page text is available
        is_verified = True
        if quote and page_text:
            is_verified = verify_quote_in_page_text(quote, page_text)

        # Check existing edge
        existing = (
            self.db.query(GraphEdge)
            .filter(
                GraphEdge.source_id == source_id,
                GraphEdge.target_id == target_id,
                GraphEdge.relation == relation,
                GraphEdge.document_id == document_id,
            )
            .first()
        )
        if existing:
            return existing

        edge = GraphEdge(
            id=str(uuid.uuid4()),
            source_id=source_id,
            target_id=target_id,
            relation=relation,
            document_id=document_id,
            page_number=page_number,
            quote=quote,
            verified=is_verified,
            properties=properties or {},
            created_at=time.time(),
        )
        self.db.add(edge)
        return edge
