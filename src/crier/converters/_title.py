"""Find a first H1 that only repeats the front matter title.

Static sites often start the page body with its title. A platform that shows its
own title field then shows the title twice.
"""

from html import unescape

from marko import Markdown, block
from marko.element import Element

from ._links import _normalize


def _text(element: Element) -> str:
    children = getattr(element, "children", "")
    if isinstance(children, str):
        return unescape(children)
    return "".join(_text(child) for child in children)


def _normal(text: str) -> str:
    return " ".join(text.split()).casefold()


def _repeated_title_span(body: str, title: str) -> tuple[int, int] | None:
    text, positions = _normalize(body)
    markdown = Markdown(extensions=["gfm"])
    for element in markdown.parse(text).children:
        if not isinstance(element, (block.Heading, block.SetextHeading)):
            continue
        # The title itself may hold Markdown, such as `code` or *emphasis*.
        titles = {_normal(title), _normal(_text(markdown.parse(title)))}
        if element.level != 1 or _normal(_text(element)) not in titles:
            return None
        start, end = element.source_span
        return positions[start], positions[end]
    return None


def repeats_title(body: str, title: str | None) -> bool:
    """Whether drop_repeated_title would change this body."""
    return drop_repeated_title(body, title) != body


def drop_repeated_title(body: str, title: str | None) -> str:
    """Remove a first heading that is an H1 equal to the title.

    Everything else stays. A body with nothing else in it also stays.
    """
    try:
        span = _repeated_title_span(body, title) if title else None
    except RecursionError:  # too deeply nested to parse
        span = None
    if span is None:
        return body
    before, after = body[: span[0]], body[span[1] :].lstrip("\r\n")
    return before + after if (before + after).strip() else body
