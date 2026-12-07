"""Exact TRUSTSE decision-formulation treatment for Increment 6A."""

from .screening import EXCLUDE, INCLUDE, MAYBE_EXCLUDE, MAYBE_INCLUDE, choice_criteria

BINARY_PROMPT = "COT-EXCL"
FOUR_WAY_PROMPT = "COT-4WAY-EXCL"
PARENT_PROMPTS = {BINARY_PROMPT: "COT", FOUR_WAY_PROMPT: "COT-4WAY"}
PARENT_TASKS = {
    BINARY_PROMPT: "Your task is to determine whether the article described in the title and abstract fields should be retained "
                   "for full-text screening or excluded at the title and abstract screening stage of the SLR.",
    FOUR_WAY_PROMPT: "Your task is to select the screening outcome that best reflects the evidence in the title and abstract "
                     "fields at this stage of the SLR.",
}
PARENT_FINAL = {
    BINARY_PROMPT: ("Based on the above criteria, should the article be retained for full-text screening?",),
    FOUR_WAY_PROMPT: (
        "Based on the criteria above, select exactly one of the four Choice outcomes:",
        "- INCLUDE: The title and abstract provide enough evidence to retain the article for full-text screening.",
        "- MAYBE_INCLUDE: The title and abstract suggest the article may be eligible, and the available information is insufficient for a definite decision.",
        "- MAYBE_EXCLUDE: The title and abstract suggest the article is unlikely to be eligible, and the available information is insufficient to establish ineligibility.",
        "- EXCLUDE: The title and abstract provide enough evidence to exclude the article under the screening protocol.",
        "Both MAYBE outcomes mean the article should be retained for further assessment.",
    ),
}
TASK = (
    "Your task is to determine whether the article described in the title and abstract fields can be excluded before human "
    "screening of the SLR corpus.",
    "",
    "Determine whether the available information provides sufficient evidence to justify excluding the article according "
    "to the screening protocol. Articles that cannot be excluded will be assessed by human reviewers.",
)
DEFINITIONS = {
    BINARY_PROMPT: {
        INCLUDE: "The available evidence does not justify excluding the article. Retain it for human screening.",
        EXCLUDE: "The available evidence justifies excluding the article under the screening protocol.",
    },
    FOUR_WAY_PROMPT: {
        INCLUDE: "The available evidence supports inclusion according to the screening protocol.",
        MAYBE_INCLUDE: "The available evidence favors inclusion, but uncertainty remains about the article's eligibility.",
        MAYBE_EXCLUDE: "The available evidence favors exclusion but is insufficient to justify excluding the article without human screening.",
        EXCLUDE: "The available evidence is sufficient to exclude the article under the screening protocol.",
    },
}


def native_criteria(prompt: str, primitive: str, options: int) -> dict[str, str] | None:
    definitions = DEFINITIONS.get(prompt)
    if definitions is None:
        return None
    if primitive != "choice" or options != len(definitions):
        raise ValueError(f"{prompt} requires Choice with exactly {len(definitions)} options.")
    return {key: definitions[key] for key in choice_criteria(options)}


def transform(parent: str, prompt: str) -> str:
    """Replace the reviewed task sentence and final section, preserving all other text."""
    task = PARENT_TASKS[prompt]
    separator = "\r\n" if "\r\n" in parent else "\n"
    heading = "4. Make a decision:"
    prefix, found, final = parent.partition(heading)
    if (not found or prefix.count(task) != 1
            or final.splitlines()[1:] != list(PARENT_FINAL[prompt]) or final.splitlines()[0].strip()):
        raise ValueError("The registered parent differs from the reviewed TRUSTSE task or final decision instructions.")
    unchanged_ending = final[len(final.rstrip("\r\n")):]
    if prompt == BINARY_PROMPT:
        decision = (
            "Based on the criteria above, does the information in the title and abstract provide sufficient evidence "
            "to exclude the article without human screening?",
            "", "Select exactly one of the two Choice outcomes:", "",
        )
        ending = ()
    else:
        decision = (
            "Based on the criteria above, assess whether the information in the title and abstract provides sufficient "
            "evidence to exclude the article without human screening. Select exactly one of the four Choice outcomes:",
            "",
        )
        ending = ("", "Only EXCLUDE permits automatic exclusion. All other outcomes require further human assessment.")
    bullets = tuple(f"- {label}: {description}" for label, description in DEFINITIONS[prompt].items())
    return (prefix.replace(task, separator.join(TASK), 1)
            + separator.join((heading, "", *decision, *bullets, *ending)) + unchanged_ending)
