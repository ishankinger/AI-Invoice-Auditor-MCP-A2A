"""MCP server exposing the Qdrant indexing tool used by the RAG chat."""
import logging
import os
import uuid

from dotenv import load_dotenv
from langchain_core.documents import Document
from langchain_qdrant import QdrantVectorStore
from langchain_text_splitters import RecursiveCharacterTextSplitter
from qdrant_client import QdrantClient

from app.common.mcp_server import create_mcp_server, run_mcp_server
from app.common.run_store import StepOutcome, run_step
from app.common.settings import INDEXING
from app.guardrails.invoice import prepare_for_index
from app.rag_agent.pipeline.models import embedding

load_dotenv()

logger = logging.getLogger(__name__)

INDEX_STEP = "index_invoice"
REPORT_STEP = "generate_report"

QDRANT_URL = os.getenv("QDRANT_URL")
COLLECTION_NAME = os.getenv("COLLECTION_NAME")

text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=100)

mcp = create_mcp_server(
    INDEXING,
    instructions=(
        "Indexes the translated invoice text and its audit report in Qdrant "
        "so the RAG agent can answer questions about processed invoices."
    ),
)


def _build_chunks(state: dict) -> list[Document]:
    invoice = state["invoice"]
    metadata = {
        "invoice_id": invoice["invoice_number"],
        "vendor": invoice["vendor_name"],
        "language": invoice["source_language"],
    }
    report_doc = Document(
        page_content=prepare_for_index(str(state["report"])),
        metadata={**metadata, "source_type": "report"},
    )
    invoice_doc = Document(
        page_content=prepare_for_index(invoice["translated_text"]),
        metadata={**metadata, "source_type": "invoice"},
    )

    chunks = (
        text_splitter.split_documents([report_doc])
        + text_splitter.split_documents([invoice_doc])
    )
    # Stable IDs make re-indexing the same invoice overwrite its chunks.
    for index, chunk in enumerate(chunks):
        unique_key = (
            f"{chunk.metadata['invoice_id']}_{chunk.metadata['source_type']}_{index}"
        )
        chunk.id = str(uuid.uuid5(uuid.NAMESPACE_DNS, unique_key))
    return chunks


def _index_invoice(state: dict) -> StepOutcome:
    chunks = _build_chunks(state)
    ids = [chunk.id for chunk in chunks]

    client = QdrantClient(url=QDRANT_URL)
    try:
        collection_exists = client.collection_exists(collection_name=COLLECTION_NAME)
    finally:
        client.close()

    if collection_exists:
        vector_store = QdrantVectorStore.from_existing_collection(
            embedding=embedding,
            collection_name=COLLECTION_NAME,
            url=QDRANT_URL,
        )
        vector_store.add_documents(documents=chunks, ids=ids)
    else:
        QdrantVectorStore.from_documents(
            documents=chunks,
            embedding=embedding,
            collection_name=COLLECTION_NAME,
            url=QDRANT_URL,
            ids=ids,
        )

    logger.info("Indexed %s chunks for invoice %s", len(chunks), state["invoice"]["invoice_number"])
    return StepOutcome(
        update={"indexed_chunks": len(chunks)},
        summary={
            "invoice_number": state["invoice"]["invoice_number"],
            "indexed_chunks": len(chunks),
            "collection": COLLECTION_NAME,
        },
    )


@mcp.tool()
def index_invoice(run_id: str) -> dict:
    """Index the translated invoice text and its audit report in Qdrant.

    Splits both documents into chunks, embeds them with the configured
    Bedrock embedding model, and upserts them with stable IDs. Requires the
    audit report to have been generated for the run.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(run_id, INDEX_STEP, _index_invoice, requires=(REPORT_STEP,))


def main() -> None:
    run_mcp_server(mcp, INDEXING)


if __name__ == "__main__":
    main()
