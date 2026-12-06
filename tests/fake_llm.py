"""A scripted stand-in for the OpenAI client, so the agent loop and the runner can be tested with no API calls."""

from types import SimpleNamespace as NS


def tool_call(name, arguments, id="c1"):
    return NS(id=id, type="function", function=NS(name=name, arguments=arguments))


def reply(content="", tool_calls=None, finish_reason=None):
    finish_reason = finish_reason or ("tool_calls" if tool_calls else "stop")
    message = NS(content=content, tool_calls=tool_calls, model_dump=lambda **kw: {"content": content})
    return NS(choices=[NS(message=message, finish_reason=finish_reason)], usage=None)


class FakeClient:
    """Replays a scripted list of replies in place of the OpenAI client. An exception in the list is raised."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.chat = NS(completions=NS(create=self.create))

    def create(self, **kwargs):
        self.requests.append(kwargs)
        item = self.replies.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item
