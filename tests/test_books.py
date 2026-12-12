import json

import pytest

from moodlebridge.client import MoodleClient
from moodlebridge.errors import MoodleBridgeError, ProtocolError, UnsafeURL
from tests.fakemoodle import BASE, TOKEN, FakeMoodle


def test_book_index_and_selected_read(client: MoodleClient, fake: FakeMoodle) -> None:
    fake.with_book()
    (book,) = client.books(101)
    assert book.module_id == 80 and book.name == "Systems handbook"
    assert [(c.id, c.title, c.level) for c in book.chapters] == [
        (501, "First & foremost", 0),
        (502, "Details", 1),
        (504, "Second", 0),
    ]
    assert not any(r.method == "GET" for r in fake.requests)
    result = client.book_chapter(101, 80, 502)
    assert result.chapter.id == 502
    assert result.text == "Chapter text\n\nVisible."
    assert len([r for r in fake.requests if r.method == "GET"]) == 1
    assert TOKEN not in json.dumps(result.to_dict())


@pytest.mark.parametrize(("module", "chapter"), [(80, 503), (80, 999), (999, 501)])
def test_unlisted_chapter_is_never_downloaded(client, fake, module, chapter):
    fake.with_book()
    with pytest.raises(MoodleBridgeError, match="visible"):
        client.book_chapter(101, module, chapter)
    assert not any(r.method == "GET" for r in fake.requests)


def test_other_course_and_unavailable_book(client, fake):
    module = fake.with_book()
    assert client.books(102) == []
    module["uservisible"] = False
    assert client.books(101) == []
    with pytest.raises(MoodleBridgeError, match="visible"):
        client.book_chapter(101, 80, 501)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/webservice/pluginfile.php/91/mod_book/chapter/501/index.html",
        BASE + "/webservice/pluginfile.php/91/mod_book/chapter/999/index.html",
        BASE + "/webservice/pluginfile.php/91/mod_folder/content/501/index.html",
    ],
)
def test_bad_chapter_url_refused(client, fake, url):
    module = fake.with_book()
    module["contents"][1]["fileurl"] = url
    with pytest.raises((ProtocolError, UnsafeURL)):
        client.book_chapter(101, 80, 501)
    assert not any(r.method == "GET" for r in fake.requests)


@pytest.mark.parametrize(
    "kind", ["invalid_json", "duplicate", "traversal", "missing_file", "wrong_context"]
)
def test_malformed_structure_fails_closed(client, fake, kind):
    module = fake.with_book()
    contents = module["contents"]
    tree = json.loads(contents[0]["content"])
    if kind == "invalid_json":
        contents[0]["content"] = "{"
    elif kind == "duplicate":
        tree.append(tree[0])
        contents[0]["content"] = json.dumps(tree)
    elif kind == "traversal":
        tree[0]["href"] = "../501/index.html"
        contents[0]["content"] = json.dumps(tree)
    elif kind == "missing_file":
        contents.pop(1)
    else:
        contents[2]["fileurl"] = contents[2]["fileurl"].replace("/91/", "/92/")
    with pytest.raises(ProtocolError):
        client.books(101)
    assert not any(r.method == "GET" for r in fake.requests)


def test_book_cli(configured, fake, run_json, run):
    fake.with_book()
    books = run_json("books", "ALG")
    assert books[0]["chapters"][1]["id"] == 502
    assert (
        run_json("books", "ALG", "--module", "80", "--chapter", "501")["text"]
        == "Chapter text\n\nVisible."
    )
    code, _, err = run("books", "ALG", "--chapter", "501")
    assert code != 0 and "requires --module" in err


@pytest.mark.anyio
async def test_book_mcp(configured, fake, store):
    from tests.test_mcp import call

    fake.with_book()
    listing = await call(store, "moodle_books", {"course_id": 101})
    assert not listing.is_error
    assert listing.structured_content["books"][0]["chapters"][0]["id"] == 501
    reading = await call(
        store, "moodle_books", {"course_id": 101, "module_id": 80, "chapter_id": 502}
    )
    assert not reading.is_error and reading.structured_content["chapter"]["id"] == 502
    missing = await call(store, "moodle_books", {"course_id": 101, "chapter_id": 502})
    assert missing.is_error


@pytest.mark.parametrize("visibility", [None, "false", 2, 0.0, []])
def test_invalid_chapter_visibility_is_reported(client, fake, visibility):
    module = fake.with_book()
    structure = module["contents"][0]
    tree = json.loads(structure["content"])
    tree[0]["hidden"] = visibility
    structure["content"] = json.dumps(tree)
    with pytest.raises(ProtocolError, match="book export structure"):
        client.books(101)
    assert not any(r.method == "GET" for r in fake.requests)


def test_boolean_level_is_rejected(client, fake):
    module = fake.with_book()
    structure = module["contents"][0]
    tree = json.loads(structure["content"])
    tree[0]["level"] = False
    structure["content"] = json.dumps(tree)
    with pytest.raises(ProtocolError):
        client.books(101)


def test_hidden_parent_excludes_subtree_and_accepts_numeric_strings(client, fake):
    module = fake.with_book()
    structure = module["contents"][0]
    tree = json.loads(structure["content"])
    tree[0]["hidden"] = "1"
    tree[2]["hidden"] = "0"
    structure["content"] = json.dumps(tree)
    (book,) = client.books(101)
    assert [chapter.id for chapter in book.chapters] == [504]
    with pytest.raises(MoodleBridgeError, match="visible"):
        client.book_chapter(101, 80, 502)
    assert not any(r.method == "GET" for r in fake.requests)
