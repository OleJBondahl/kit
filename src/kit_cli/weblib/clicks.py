"""When `kit web render --click TEXT` stops clicking. Stdlib only, so tests can import it; browser.py runs under uvx."""

MAX_CLICKS = 100


def should_continue(before_len: int, after_len: int, done: int, *, visible: bool) -> bool:
    """Click again only while the text is still there, the last click grew the page (a "Load more"), and the cap is not reached.

    A tab label does not grow the page when clicked a second time, so it is clicked once.
    """
    return visible and after_len > before_len and done < MAX_CLICKS
