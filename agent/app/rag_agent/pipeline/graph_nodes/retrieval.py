from pydantic import BaseModel, Field
from typing import Optional, Literal
from app.rag_agent.pipeline.models import llm
from app.rag_agent.pipeline.state import AgentState
from langchain_qdrant import QdrantVectorStore
from qdrant_client.http import models as qdrant_models
from app.rag_agent.pipeline.models import embedding
from dotenv import load_dotenv
from qdrant_client import QdrantClient
import os
from rich import print as rprint
from app.prompts.loader import load_prompt

load_dotenv()



def retrieval_agent(state: AgentState) -> AgentState:

    print("Retrieval Node Started")

    QDRANT_URL = os.getenv("QDRANT_URL")
    COLLECTION_NAME = os.getenv("COLLECTION_NAME")
    client = QdrantClient(url=QDRANT_URL)

    class QueryUnderstanding(BaseModel):
        search_query: str = Field(
            description="The user's information request, without the invoice ID"
        )

        invoice_id: Optional[str] = Field(
            default=None,
            description="Invoice ID explicitly mentioned by the user, or None.for example it will be something like 'INV-1001'"
        )

        source_type : Literal["report", "invoice"] | None = Field(
            default = None,
            description = "Source type either expilicitly mentioned or if the query asks for any discripency then use source type as report else invoice "
        )



    query_llm = llm.with_structured_output(QueryUnderstanding)
    user_query = state["query"]

    prompt = load_prompt("rag_retrieval_prompt.json").format(user_query=user_query)

    result = query_llm.invoke(prompt)
    search_query =  result.search_query
    invoice_id_filter = result.invoice_id
    source_type = result.source_type

    print("Invoice id: ", invoice_id_filter)
    print("Soruce type: ", source_type)

    # Connect to the existing Qdrant collection
    vector_store = QdrantVectorStore(
        client=client,
        collection_name=COLLECTION_NAME,
        embedding=embedding,
    )

    # Apply filter only if invoice ID is provided
    if invoice_id_filter is not None and source_type is not None:

        qdrant_filter = qdrant_models.Filter(
            must=[
                qdrant_models.FieldCondition(
                    key="metadata.invoice_id",
                    match=qdrant_models.MatchValue(
                        value=invoice_id_filter
                    )
                ) , 
                qdrant_models.FieldCondition(
                    key="metadata.source_type",
                    match=qdrant_models.MatchValue(
                        value=source_type
                    )
                )
            ]
        )

        retrieved_docs = vector_store.similarity_search(
            query=search_query,
            k=4,
            filter=qdrant_filter
        )
        
    elif source_type is not None:
        # No invoice ID: search across all invoices

        qdrant_filter = qdrant_models.Filter(
            must=[
                qdrant_models.FieldCondition(
                    key="metadata.source_type",
                    match=qdrant_models.MatchValue(
                        value=source_type
                    )
                ) , 
            ]
        )

        retrieved_docs = vector_store.similarity_search(
            query=search_query,
            k=4,
            filter = qdrant_filter
        )


    elif invoice_id_filter is not None:
        # Invoice ID found but source type is none
        
        qdrant_filter = qdrant_models.Filter(
            must=[
                qdrant_models.FieldCondition(
                    key="metadata.invoice_id",
                    match=qdrant_models.MatchValue(
                        value=invoice_id_filter
                    )
                ) , 
            ]
        )

        retrieved_docs = vector_store.similarity_search(
            query=search_query,
            k=4,
            filter = qdrant_filter
        )


    else:
        retrieved_docs = vector_store.similarity_search(
            query=search_query,
            k=4,
        )



    rprint(retrieved_docs)

    # Return results to LangGraph state
    print("Retrieval Agent Done")
    return {"retrieved_docs": retrieved_docs}
