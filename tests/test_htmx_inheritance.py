"""HTMX passes hx-target down to child elements. A request element inside a
container that sets hx-target therefore swaps into the container's target
unless it names its own; the rule preview did, replacing the whole rules
dialog (v0.2.0). Every request element under an hx-target must name its own.

Also: the `changed` trigger modifier compares the `value` of the element the
event comes from (htmx 1.9). A <form> or <div> has no value, so `changed`
there never fires; the rule preview never updated while typing.

hx-swap is inherited the same way: the Holdings ticker check had its own target
but took the form's hx-swap="none", so its answer was thrown away. And
hx-disabled-elt is read from the element sending the request and its
ancestors, never from a child: on a submit button inside an htmx form it did
nothing, so a double click sent two requests. Put on the form instead, it is
inherited by request elements inside it (the rule preview resolved
`find button` inside itself, got null, and htmx threw): such a form needs
hx-disinherit="hx-disabled-elt".

Limits: each template is read on its own, so a partial included under another
template's hx-target container isn't checked against it (rental_details.html's
forms inherit #rental-details on purpose); and Jinja tags are dropped, keeping
both branches of an {% if %}."""
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parent.parent / "app" / "templates"
VOID = {"input", "br", "img", "meta", "link", "hr", "source", "area", "col", "embed", "param", "track", "wbr"}
REQUESTS = ("hx-get", "hx-post", "hx-put", "hx-delete", "hx-patch")


def inherited(stack, name):
    """The value an element inherits for `name`, as htmx 1.9.12 resolves it:
    walking up, an ancestor whose hx-disinherit lists the name (or "*") stops
    the search, whether or not it sets it; else the nearest ancestor's value."""
    for _, attrs in reversed(stack):
        blocked = attrs.get("hx-disinherit", "").split()
        if "*" in blocked or name in blocked:
            return None
        if name in attrs:
            return attrs[name]
    return None


class InheritedTargets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []     # (tag, attrs)
        self.found = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        line = self.getpos()[0]
        if any(name in attrs for name in REQUESTS):
            for name, problem in (("hx-target", "would swap into {}"), ("hx-swap", "would take hx-swap={}"),
                                  ("hx-disabled-elt", "would take hx-disabled-elt={}")):
                value = inherited(self.stack, name)
                if value and name not in attrs:
                    self.found.append(f"line {line}: <{tag}> " + problem.format(value))
        elif "hx-disabled-elt" in attrs:
            self.found.append(f"line {line}: <{tag}> hx-disabled-elt is ignored: it doesn't send the request")
        for spec in attrs.get("hx-trigger", "").split(","):
            words = spec.split()
            if "changed" in words and not changed_can_fire(tag, spec):
                self.found.append(f"line {line}: `{spec.strip()}` never fires: its source has no value")
        if tag not in VOID:
            self.stack.append((tag, attrs))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


VALUE_TAGS = ("input", "select", "textarea")


def changed_can_fire(tag: str, spec: str) -> bool:
    """`changed` needs a source with a value: the element itself, or `from:` one."""
    source = re.search(r"from:(\S+(?: \S+)?)", spec)
    if not source:
        return tag in VALUE_TAGS
    target = source.group(1)
    if target.startswith("closest "):
        return target.split()[1] in VALUE_TAGS
    return target.startswith("#") or target.split(":")[0] in VALUE_TAGS   # an id: assumed an input


def inherited_targets(source: str) -> list[str]:
    source = re.sub(r"{#.*?#}", "", source, flags=re.S)
    source = re.sub(r"{%.*?%}", "", source, flags=re.S)   # keep both branches' tags
    parser = InheritedTargets()
    parser.feed(source)
    return parser.found


@pytest.mark.parametrize("path", sorted(TEMPLATES.rglob("*.html")), ids=lambda p: str(p.relative_to(TEMPLATES)))
def test_no_request_element_inherits_hx_target(path):
    assert inherited_targets(path.read_text()) == []


def test_the_check_catches_the_rule_preview_bug():
    before = '''<form hx-post="/categories/1/rules" hx-target="#rules-modal-content">
        <div id="rule-preview" hx-get="/categories/rules/preview" hx-trigger="load"></div></form>'''
    assert inherited_targets(before) == ["line 2: <div> would swap into #rules-modal-content"]


def test_the_check_catches_changed_on_a_form():
    before = '<form><div id="p" hx-get="/x" hx-target="this" hx-trigger="input changed delay:400ms from:closest form"></div></form>'
    assert inherited_targets(before) == [
        "line 1: `input changed delay:400ms from:closest form` never fires: its source has no value"]
    ok = '<form hx-get="/t" hx-target="#t" hx-trigger="input changed delay:400ms from:#filter-search"></form>'
    assert inherited_targets(ok) == []


def test_the_check_catches_inherited_swap_and_misplaced_disabled_elt():
    ticker = '''<form hx-post="/h" hx-swap="none">
        <input hx-post="/holdings/validate-ticker" hx-target="#ticker-status"></form>'''
    assert inherited_targets(ticker) == ["line 2: <input> would take hx-swap=none"]
    button = '<form hx-post="/s" hx-swap="none"><button type="submit" hx-disabled-elt="this">Save</button></form>'
    assert inherited_targets(button) == [
        "line 1: <button> hx-disabled-elt is ignored: it doesn't send the request"]


def test_the_check_catches_an_inherited_disabled_elt():
    preview = '''<form hx-post="/r" hx-target="#t" hx-swap="innerHTML" hx-disabled-elt="find button">
        <div hx-get="/p" hx-target="this" hx-swap="innerHTML"></div></form>'''
    assert inherited_targets(preview) == ["line 2: <div> would take hx-disabled-elt=find button"]
    fixed = preview.replace('hx-disabled-elt="find button"', 'hx-disabled-elt="find button" hx-disinherit="hx-disabled-elt"')
    assert inherited_targets(fixed) == []
