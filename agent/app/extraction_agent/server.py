"""Serve the extraction agent over A2A."""
from app.common.a2a_server import serve_agent
from app.common.settings import EXTRACTION
from app.extraction_agent.agent import root_agent


def main() -> None:
    serve_agent(root_agent, EXTRACTION)


if __name__ == "__main__":
    main()
