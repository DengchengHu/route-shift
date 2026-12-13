from openai import OpenAI
from pathlib import Path
from dotenv import load_dotenv
import os


load_dotenv(Path(__file__).with_name(".env"))
api_key = os.getenv("LLM_API_KEY")

client = OpenAI(
    base_url=os.getenv("LLM_BASE_URL"),
    api_key=api_key
)

tools = [{
    "type": "web_search",
    "max_keyword": 2,
}]

# 创建一个对话请求
response = client.responses.create(
    model="doubao-seed-2-1-lite-260915",
    input=[{"role": "user", "content": "你好，请回复！"}],
)

print(response)
print("------------------------------")
print(response.output_text)
