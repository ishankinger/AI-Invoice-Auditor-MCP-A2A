import os
import asyncio
import litellm
from dotenv import load_dotenv
from ragas.embeddings.base import embedding_factory
from ragas.llms import llm_factory
from ragas.metrics.collections import (
    AnswerRelevancy,
    ContextRelevance,
    Faithfulness,
)
from app.rag_agent.pipeline.state import AgentState

load_dotenv()



# 1. Initialize evaluator LLM once

evaluator_llm = llm_factory(
    model=f"bedrock/{os.getenv('CHAT_MODEL_ID')}",
    provider="litellm",
    client=litellm.acompletion,
    temperature=0.0,
    top_p=None,
    max_tokens=4096,
    aws_region_name=os.getenv("CHAT_REGION_NAME"),
)


# 2. Initialize evaluator embeddings once

evaluator_embeddings = embedding_factory(
    "litellm",
    model=f"bedrock/{os.getenv('EMBEDDING_MODEL_ID')}",
    interface="modern",
    aws_region_name=os.getenv("EMBEDDING_REGION_NAME"),
)



# 3. Create metric objects

answer_relevancy_metric = AnswerRelevancy(
    llm=evaluator_llm,
    embeddings=evaluator_embeddings,
)

faithfulness_metric = Faithfulness(
    llm=evaluator_llm,
)

context_relevance_metric = ContextRelevance(
    llm=evaluator_llm,
)


# 4. Reflection agent


async def reflection_agent(state: AgentState) -> AgentState:

    print("Reflection Agent Started")

    query_type = state["query_type"]

    if(query_type.lower() == "general"):
        print("Query type is General-Query , No Need to do RAGAS")
        print("Reflection Agent Done")

        return {"average_ragas_score": 1.0}



    retry_count = state["retry_count"]
    max_retry_count = state["max_retry_count"]

    query = state["query"]
    answer = state["answer"]

    retrieved_contexts = [
        doc.page_content
        for doc in state["retrieved_docs"]
    ]

    fallback_message = """I couldn't generate a sufficiently reliable answer from the available documents. The retrieved context may be incomplete or insufficient to answer your question accurately. Please try rephrasing your question or provide additional information."""
    

    # Handle empty retrieved context

    if not retrieved_contexts:

        print("No retrieved context available")

        if retry_count >= max_retry_count:
            return {
                "answer": fallback_message,
                "average_ragas_score": 0.0,
                "retry_count": retry_count + 1,
            }

        return {
            "retry_count": retry_count + 1,
            "average_ragas_score": 0.0,
        }

    # Run all three evaluations concurrently


    relevance_result, faithfulness_result, context_result = (
        await asyncio.gather(

            answer_relevancy_metric.ascore(
                user_input=query,
                response=answer,
            ),

            faithfulness_metric.ascore(
                user_input=query,
                response=answer,
                retrieved_contexts=retrieved_contexts,
            ),

            context_relevance_metric.ascore(
                user_input=query,
                retrieved_contexts=retrieved_contexts,
            ),
        )
    )


    # Extract scores

    relevance_score = float(relevance_result.value)
    groundedness_score = float(faithfulness_result.value)
    context_score = float(context_result.value)

    average_score = (relevance_score + groundedness_score + context_score) / 3

    print("Answer Relevancy:", relevance_score)
    print("Faithfulness:", groundedness_score)
    print("Context Relevance:", context_score)
    print("AVERAGE RAGAS SCORE:", average_score)

    print("Reflection Agent Done")


    # Retry / fallback logic

    if average_score <= 0.7:

        if retry_count >= max_retry_count:
            return {
                "answer": fallback_message,
                "average_ragas_score": average_score,
                "retry_count": retry_count + 1,
            }

        return {
            "average_ragas_score": average_score,
            "retry_count": retry_count + 1,
        }


    return {
        "average_ragas_score": average_score,
    }
