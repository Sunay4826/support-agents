"""Choose the AI model that agents think with."""

from collections.abc import Sequence

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from desk.demo_model import DemoModel
from desk.settings import settings

Model = Runnable[Sequence[BaseMessage], AIMessage]


def _available() -> list[BaseChatModel]:
    models: list[BaseChatModel] = []
    if settings.openai_api_key:
        models.append(
            ChatOpenAI(
                model=settings.openai_model,
                api_key=SecretStr(settings.openai_api_key),
                use_responses_api=True,  # the older API cannot combine tools with reasoning
                timeout=60,
            )
        )
    if settings.anthropic_api_key:
        models.append(
            ChatAnthropic(
                model_name=settings.anthropic_model,
                api_key=SecretStr(settings.anthropic_api_key),
                max_tokens_to_sample=4096,
                timeout=60,
                stop=None,
            )
        )
    return models or [DemoModel()]


def model_with(tools: Sequence[BaseTool]) -> Model:
    """A model that knows these tools. If the first provider fails, the next one is asked."""
    first, *others = [m.bind_tools(tools) for m in _available()]
    return first.with_fallbacks(others) if others else first
