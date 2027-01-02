# Parallel analysis chains using RunnableParallel
from typing import Literal

from langchain_core.output_parsers import CommaSeparatedListOutputParser, StrOutputParser
from langchain_core.runnables import RunnableLambda, RunnableParallel, RunnablePassthrough
from pydantic import BaseModel, Field

from actionflow.guard import guard_chain
from actionflow.llm import fallback_model, llm, main_model
from actionflow.prompts import get_prompt


class ActionItem(BaseModel):
    task: str = Field(description="Clear, concise description of the actionable task")
    owner: str = Field(description="Responsible person/team explicitly stated in notes, or 'not_available'")
    deadline: str = Field(description="Deadline explicitly stated in notes, or 'not_available'")
    priority: Literal["High", "Medium", "Low"] = Field(
        description="High if deadline/urgent, Medium if owner without deadline, Low if optional or no owner & no deadline"
    )


class ActionList(BaseModel):
    actions: list[ActionItem] = Field(default_factory=list)


def make_text_chain(name: str):
    # Fetch prompt at runtime so Langfuse prompt/label changes apply without restart.
    return RunnableLambda(lambda x, n=name: (get_prompt(n) | llm | StrOutputParser()).invoke(x))


# Structured extraction chain with fallback model
def _extract(x):
    prompt = get_prompt("extract_actions")
    chain = prompt | main_model.with_structured_output(ActionList).with_fallbacks(
        [fallback_model.with_structured_output(ActionList)]
    )
    return chain.invoke(x)


extract_chain = RunnableLambda(_extract)

# Comma-separated topic extraction chain (using partial() to inject format instructions)
list_parser = CommaSeparatedListOutputParser()


def _topics(x):
    prompt = get_prompt("topics").partial(format_instructions=list_parser.get_format_instructions())
    return (prompt | llm | list_parser).invoke(x)


topics_chain = RunnableLambda(_topics)

# Run all 5 LLM checks in parallel while passing through preprocessed fields
analysis = RunnableParallel(
    guard=guard_chain,
    actions_result=extract_chain,
    meeting_type=make_text_chain("meeting_type"),
    topics=topics_chain,
    summary=make_text_chain("summary"),
    notes=RunnablePassthrough().pick("notes"),
    pre_flags=RunnablePassthrough().pick("pre_flags"),
    redaction_count=RunnablePassthrough().pick("redaction_count"),
)
