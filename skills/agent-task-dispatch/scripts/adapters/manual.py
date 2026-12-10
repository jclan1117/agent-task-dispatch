"""A chat model in a browser or app, used by pasting: no command line, no sandbox, no meter.

Set default_adapter = "manual" when the user has no helper agent installed. `run` then builds
one file to paste (the same as `run --manual` with any other adapter) and `submit` brings the
reply back. Spending is not known, so the ledger records none.
"""

from adapters import Adapter, StartError


class Manual(Adapter):
    name = "manual"
    models = ("chat",)
    default_model = "chat"

    def prepare(self, ctx):
        raise StartError("a chat model cannot be started from here: use run --manual and paste")

    def detect(self):
        return True, True, "paste into any chat model with run --manual"


ADAPTER = Manual
