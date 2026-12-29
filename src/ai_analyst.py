"""The Copilot: answers a business question with verified calculations.

Python calculates and Claude explains. Without an API key, or when Claude fails, fixed
rules answer instead, so the app always works. See:

- ai_tools.py: the approved calculations
- ai_offline.py: answers without any AI service
- ai_claude.py: the connection to Claude
- ai_checks.py: compares the numbers of an answer with the results
"""

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from src import ai_claude
from src.ai_checks import find_unsupported_numbers
from src.ai_offline import NotUnderstood, answer_offline
from src.ai_tools import Dataset, ToolError, ToolResult

MAX_QUESTION_LENGTH = 1_000


@dataclass(frozen=True)
class Answer:
    """An answer with everything needed to check it."""

    question: str
    text: str
    source: str  # "Claude" or "Offline rules"
    results: list[ToolResult] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    unsupported_numbers: list[str] = field(default_factory=list)
    problem: str = ""  # Why Claude was not used, or why there is no answer.
    is_answered: bool = True
    usage: ai_claude.Usage | None = None


def is_ai_configured() -> bool:
    """Return True when credentials for the Claude API are available."""
    return ai_claude.is_configured()


def answer_question(
    dataset: Dataset, question: str, client: Any = None,
    history: list[tuple[str, str]] = (),
) -> Answer:
    """Answer a question with Claude, or with the offline rules.

    Args:
        client: An Anthropic client. None means that nothing leaves this computer.
        history: Earlier questions and answers, for follow-up questions to Claude.
    """
    question = question.strip()[:MAX_QUESTION_LENGTH]
    problem = ""
    if client is not None:
        try:
            text, results, usage = ai_claude.answer_with_claude(client, dataset, question, history)
        except ai_claude.ProviderError as error:
            problem = f"{error} The offline rules answered instead."
        else:
            evidence = [r.for_model() for r in results] + [r.arguments for r in results]
            earlier = [text for _, text in history]
            return Answer(
                question, text, "Claude", results,
                unsupported_numbers=find_unsupported_numbers(text, [question, *earlier, *evidence]),
                usage=usage,
            )  # fmt: skip
    try:
        text, results, assumptions = answer_offline(dataset, question)
    except (NotUnderstood, ToolError) as error:
        return Answer(question, str(error), "Offline rules", problem=problem, is_answered=False)
    return Answer(question, text, "Offline rules", results, assumptions, problem=problem)


def build_dataset_context(
    column_profile: pd.DataFrame, numeric_summary: pd.DataFrame
) -> str:
    """Format analytics results as text for a Claude prompt.

    Column names and aggregates (including minimum and maximum) are included;
    individual rows are not.
    """
    sections = ["## Columns", column_profile.to_csv(index=False)]
    if not numeric_summary.empty:
        sections += ["## Numeric summary", numeric_summary.to_csv(index=False)]
    return "\n".join(sections)
