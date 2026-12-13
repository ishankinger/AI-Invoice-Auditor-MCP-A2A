"""Serve the translation agent over A2A."""
from app.common.a2a_server import serve_agent
from app.common.settings import TRANSLATION
from app.translation_agent.agent import root_agent


def main() -> None:
    serve_agent(root_agent, TRANSLATION)


if __name__ == "__main__":
    main()
