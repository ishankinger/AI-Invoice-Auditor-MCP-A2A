import os
from dotenv import load_dotenv
from langchain_aws import ChatBedrockConverse, BedrockEmbeddings

load_dotenv()

llm = ChatBedrockConverse(
    model_id=os.getenv("CHAT_MODEL_ID"),
    region_name=os.getenv("CHAT_REGION_NAME"),
    max_tokens=2048,
    temperature=0.7
)

embedding = BedrockEmbeddings(
    model_id=os.getenv("EMBEDDING_MODEL_ID"),
    region_name=os.getenv("EMBEDDING_REGION_NAME")
)
