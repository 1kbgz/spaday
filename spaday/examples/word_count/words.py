"""Only this module runs in the browser."""


def count(event):
    text = event.currentTarget.value
    output = event.currentTarget.closest("section").querySelector("output")
    words = len(text.split())
    characters = len(text)
    output.textContent = f"{words} {'word' if words == 1 else 'words'} · {characters} {'character' if characters == 1 else 'characters'}"


def select_all(event):
    field = event.currentTarget.closest("section").querySelector("textarea")
    field.focus()
    field.select()
