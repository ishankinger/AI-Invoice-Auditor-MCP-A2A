import os
from dotenv import load_dotenv
from litellm import completion
from langchain_core.messages import AIMessage
from app.rag_agent.pipeline.state import AgentState
from pydantic import BaseModel, Field
from typing import Literal
from langchain_core.messages import HumanMessage , AIMessage
from app.prompts.loader import load_prompt
from app.rag_agent.pipeline.persona_loader import load_rag_persona

def generation_agent(state: AgentState) -> AgentState:

    print("Generation Agent Starts")
    load_dotenv()
    
    # Read model names from .env
    MODELS = {
        "nova": os.getenv("NOVA_MODEL"),
        "claude": os.getenv("CLAUDE_MODEL"),
        "cohere": os.getenv("COHERE_MODEL"),
    }

    ROUTER_MODEL = os.getenv("ROUTER_MODEL")


    # Validate configuration
    if not ROUTER_MODEL or not all(MODELS.values()):
        raise ValueError("Missing model configuration in .env")


    query_with_context = state["final_query_including_context"]
    print(state["final_query_including_context"])



    # Claude chooses the generation model

    prompt_find_generation_model = load_prompt("rag_model_selection_prompt.json")


    class ModelSelection(BaseModel):
        model: Literal["nova", "cohere", "claude"] = Field(
            description="The generation model selected for the query"
    )
    
    router_response = completion(
        model=ROUTER_MODEL,
        messages=[
            {"role": "user", "content": query_with_context},
        ],
        system = prompt_find_generation_model,
        temperature=0,
        response_format=ModelSelection,
    )

    selected_model = ModelSelection.model_validate_json(
        router_response.choices[0].message.content
    ).model

    selected_model = "claude"
    
    # Validate the router's decision
    print("Available Models : ",list(MODELS.keys()))
    print("Selected Model : ", selected_model)

    if selected_model not in MODELS:
        raise ValueError(
            f"Invalid model selected: {selected_model}"
        )


    

    # Generate the final answer and query type

    prompt_generate_final_answer = "\n\n".join((
        load_rag_persona(),
        load_prompt("rag_answer_prompt.json"),
    ))


    class GeneratedResponse(BaseModel):
        answer: str = Field(
            description="The final answer to the user's query"
        )

        query_type: Literal["general", "invoice"] = Field(
            description=("""Use general for general knowledge and personal or conversation-history questions.Use invoice for questions requiring specific invoice or financial-record evidence. """
            )
        )


    history = []
    for message in state.get("messages" , []):
        if isinstance(message , HumanMessage):
            history.append({
                "role" : "user" , 
                "content" : message.content
            })
        elif isinstance(message , AIMessage):
            history.append({
                "role" : "assistant",
                "content" : message.content
            })

    # Add the current query with retrieved context

    messages = history + [{
        "role" : "user",
        "content" : query_with_context
    }]

    answer_response = completion(
        model=MODELS[selected_model],
        messages=messages,
        system = prompt_generate_final_answer,
        temperature=0.4,
        response_format=GeneratedResponse,
    )


    generated_response = GeneratedResponse.model_validate_json(
        answer_response.choices[0].message.content
    )


    generated_answer = generated_response.answer.strip()
    query_type = generated_response.query_type.strip().lower()


    print("GENERATED ANSWER:", generated_answer)
    print("QUERY TYPE:", query_type)
    print("Generation agent done")


    # 4. Return updates to LangGraph state
    return {
        "answer": generated_answer,
        "query_type" : query_type,
        "selected_generation_model": selected_model,
        "messages": [ AIMessage(content=generated_answer) ]
    }
