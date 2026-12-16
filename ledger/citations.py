"""Bind local Q&A references to this answer's final evidence only."""
import re
from collections import Counter


def unique_numbers(evidence):
    # Two passages from the same record must be cited by position. Neither
    # the model nor a successor/comparison can select one by record ID alone.
    counts = Counter(row["id"] for row in evidence)
    return {row["id"]: row["number"] for row in evidence if counts[row["id"]] == 1}


BRACKETS = re.compile(r"\[([^\[\]\n]*)\]|【([^【】\n]*)】|［([^［］\n]*)］")
CITATION_TOKEN = re.compile(r"[-+]?\d+|[0-9a-fA-F]{8,}|[a-zA-Z0-9_]+(?:-[a-zA-Z0-9_]+)+")
SEPARATOR = re.compile(r"[,，、;；]")
LABELS = re.compile(r"编号\s*([0-9]+(?:\s*[,，、]\s*[0-9]+)*)(?![0-9a-zA-Z_.-])")
REFERENCE = re.compile(r"\[([0-9]+)\]")


def normalize_answer(answer, evidence, numbers):
    positions = {str(row["number"]): row for row in evidence}
    ids = {row["id"] for row in evidence}
    labels = {n: {part.strip() for group in LABELS.findall(row["excerpt"]) for part in SEPARATOR.split(group)}
              for n, row in positions.items()}

    def reference(match):
        body = next(group for group in match.groups() if group is not None)
        tokens = [part.strip() for part in SEPARATOR.split(body)]
        # Leave ordinary bracketed prose alone. Never parse a suffix, prefix
        # or substring of a missing ID as a valid evidence number.
        if not any(token in ids or CITATION_TOKEN.fullmatch(token) for token in tokens):
            return match[0]
        result = []
        for token in tokens:
            if token.isdecimal():
                number = token if token in positions else "?"
            else:
                number = numbers.get(token, "?")
            result.append(f"[{number}]")
        return "".join(result)

    def check_labels(match):
        # An explicit record label in prose is not a citation position.
        # Check only sentences with labelled excerpts. Do not try to infer
        # labels from titles, source order or unrelated numbers in the text.
        sentence = match[0]
        if "编号" not in sentence:
            return sentence
        cited = [labels[n] for n in REFERENCE.findall(sentence) if n in labels]
        if not cited or not all(cited):
            return sentence
        supported = set().union(*cited)

        def verify(claim):
            if all(n.strip() in supported for n in SEPARATOR.split(claim[1])):
                return claim[0]
            # Suppress the unsupported label list only. A valid position
            # still links to the original passage, never to a guessed label.
            return "编号[?]"

        return LABELS.sub(verify, sentence)

    normalized = BRACKETS.sub(reference, answer)
    return re.sub(r"[^。！？\n]+", check_labels, normalized)
