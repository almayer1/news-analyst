from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    # LLM
    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "llama3.2"

    # Tavily
    tavily_api_key: str

    # Agent
    max_iterations: int = 10
    min_searches: int = 3
    max_searches: int = 5
    context_tokens: int = 16384  # Ollama's default is too small for several searches

    model_config = {"env_file": ".env"}

settings = Settings()
