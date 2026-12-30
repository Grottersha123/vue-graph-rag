"""Import FAQ collections as independently chunked, pending documents."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

from vue_rag.application.rag.preparation.chunking import make_chunks, split_text
from vue_rag.domain import graph
from vue_rag.domain.base import stable_id
from vue_rag.domain.invariants import validate_graph
from vue_rag.domain.snapshot import GraphSnapshot
from vue_rag.ports.ingestion import RuntimeFileStore


@dataclass(frozen=True)
class Entry:
    title: str
    external_id: str
    source: str
    content: bytes
    chunks: tuple[str, ...]


@dataclass(frozen=True)
class FaqPreview:
    entries: tuple[Entry, ...]
    skipped: int
    base: GraphSnapshot


def _sections(text: str) -> Iterator[tuple[str, str, int]]:
    title, start, fence = "", 0, ""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        marker = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if fence:
            if line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                fence = ""
        elif marker:
            fence = marker[1]
        elif heading := re.fullmatch(r" {0,3}##[ \t]+(.+?)\s*", line):
            if title:
                yield title, "\n".join(lines[start:i]).strip(), start
            title, start = heading[1].strip(), i + 1
    if title:
        yield title, "\n".join(lines[start:]).strip(), start


def preview_faq(snapshot: GraphSnapshot, payload: bytes, filename: str) -> FaqPreview:
    if len(payload) > 20 * 1024 * 1024:
        raise ValueError("FAQ file exceeds 20 MiB")
    if not any(s.id == "local_file" for s in snapshot.source_types) or not any(
        s.id == "downloaded" for s in snapshot.statuses
    ):
        raise ValueError("Initialize local_file and downloaded first")
    current = {v.id: v.sha256 for v in snapshot.document_versions if v.is_current}
    hashes = {
        e.source_id: current[e.target_id]
        for e in snapshot.has_versions
        if e.target_id in current
    }
    known = {d.external_id: hashes.get(d.id) for d in snapshot.documents}
    entries: list[Entry] = []
    skipped = 0
    for title, answer, line in _sections(payload.decode("utf-8-sig")):
        identity = re.match(r"<!-- faq_id: (faq-[a-z0-9-]+) -->\s*", answer)
        if identity:
            answer = answer[identity.end() :]
        marker = re.match(r"<!-- source: ([^\n]+?) -->\s*", answer)
        source = marker[1] if marker else f"{filename}:{line}"
        answer = answer[marker.end() :].strip() if marker else answer
        if not re.sub(r"<!--.*?-->", "", answer, flags=re.S).strip():
            raise ValueError(f"Empty answer at line {line}")
        key = "faq:" + (
            identity[1] if identity else stable_id("question", " ".join(title.casefold().split()))
        )
        body = f"## {title}\n\n{answer}\n"
        content = f"<!-- source: {source} -->\n\n{body}".encode()
        digest = hashlib.sha256(content).hexdigest()
        if key in known:
            if known[key] != digest:
                raise ValueError(f"Conflicting FAQ at line {line}")
            skipped += 1
            continue
        known[key] = digest
        entries.append(Entry(title, key, source, content, split_text(body)))
    if not entries and not skipped:
        raise ValueError("No FAQ sections (## question) found")
    return FaqPreview(tuple(entries), skipped, snapshot)


def commit_faq(
    snapshot: GraphSnapshot, plan: FaqPreview, store: RuntimeFileStore, now: datetime
) -> GraphSnapshot:
    if plan.base is not snapshot:
        raise ValueError("FAQ preview is stale")
    docs, versions, chunks, hv, hc, hs, ht, files = [], [], [], [], [], [], [], []
    props = tuple(
        graph.CustomProperty(name=k, value=v)
        for k, v in (
            ("knowledge_kind", "curated_faq"),
            ("review_status", "pending"),
            ("reusable_as_policy", False),
        )
    )
    for e in plan.entries:
        doc = stable_id("doc", "markdown", e.external_id)
        ver = stable_id("version", doc, "1")
        path = f"sources/{doc}/v1/source.md"
        docs.append(
            graph.Document(
                id=doc,
                title=e.title,
                source_name=e.source,
                content_format="markdown",
                source_url="",
                external_id=e.external_id,
                is_active=False,
                custom_properties=props,
            )
        )
        versions.append(
            graph.DocumentVersion(
                id=ver,
                version=1,
                sha256=hashlib.sha256(e.content).hexdigest(),
                local_path=path,
                created_at=now,
                is_current=True,
                error="",
            )
        )
        files.append((path, e.content))
        hv.append(graph.HasVersion.model_validate({"from": doc, "to": ver}))
        hs.append(graph.HasStatus.model_validate({"from": ver, "to": "downloaded"}))
        ht.append(graph.HasSourceType.model_validate({"from": doc, "to": "local_file"}))
        for chunk in make_chunks(ver, e.chunks):
            chunks.append(chunk)
            hc.append(graph.HasChunk.model_validate({"from": ver, "to": chunk.id}))
    additions = dict(
        documents=docs,
        document_versions=versions,
        chunks=chunks,
        has_versions=hv,
        has_chunks=hc,
        has_statuses=hs,
        has_source_types=ht,
    )
    result = snapshot.model_copy(
        update={k: getattr(snapshot, k) + tuple(v) for k, v in additions.items()}
    )
    if not validate_graph(result).is_valid:
        raise ValueError("Invalid FAQ graph")
    store.write_files(tuple(files))
    return result
