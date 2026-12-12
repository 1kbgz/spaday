"""The complete application code shipped to both interpreters."""


class Counter:
    def __init__(self, name, count=0):
        self.name = name
        self.count = count

    def decrement(self):
        self.count -= 1


def select_record(event):
    section = event.currentTarget.closest("section")
    field = section.querySelector("input")
    field.value = event.detail.id
    field.focus()
