import json
from app.rag_agent.pipeline.state import AgentState
from app.rag_agent.pipeline.models import llm
from dotenv import load_dotenv
from app.prompts.loader import load_prompt


def augmentation_agent(state: AgentState) -> AgentState:

    load_dotenv()

    print("Augmentation Agent Start")

    query = state["query"]
    retrieved_docs = state["retrieved_docs"]

    # Handle empty results
    if not retrieved_docs:
        print("Empty retrieved docs in augmentation")
        return {
            "retrieved_docs": [],
            "final_query_including_context": query
        }

    # Prepare documents for the LLM
    documents_text = "\n\n".join(
        f"DOCUMENT {i + 1}:\n{doc.page_content}"
        for i, doc in enumerate(retrieved_docs)
    )

    prompt = load_prompt("rag_augmentation_prompt.json").format(
        query=query, documents_text=documents_text
    )

    try:
        response = llm.invoke(prompt)

        result = json.loads(response.content)

        scores = {
            item["document"]: item["score"]
            for item in result["scores"]
        }

        # Sort documents from most to least relevant
        reranked_docs = [
            doc
            for index, doc in sorted(
                enumerate(retrieved_docs, start=1),
                key=lambda item: scores.get(item[0], 0),
                reverse=True
            )
        ]

    except (ValueError, KeyError, TypeError) as e:
        print(f"LLM reranking failed: {e}")
        # Safely continue with the original retrieval order
        reranked_docs = retrieved_docs

    context = "\n\n".join(
        doc.page_content for doc in reranked_docs
    )

    final_query_including_context = f"""Query:\n{query}\n\n Answer from the context provided below.\nContext:\n{context}"""

    print("Augmentation Agent Done")

    return {
        "retrieved_docs": reranked_docs,
        "final_query_including_context": final_query_including_context
    }
