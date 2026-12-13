from langgraph.graph import MessagesState
from typing import List , Optional , Dict , Any
from langchain_core.documents import Document

class AgentState(MessagesState):
    query: str #input -> user will provide
    filter: Optional[str] #input -> None
    extracted_data:Dict[str , Any]
    retrieved_docs: List[Document]
    final_query_including_context: str
    selected_generation_model:str
    average_ragas_score:float
    retry_count:int #input -> 0
    max_retry_count:int  #input -> 3
    query_type:str
    answer: str