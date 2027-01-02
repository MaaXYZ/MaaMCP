"""Real AgentServer child, using only a temporary evidence file (no device actions)."""
import json
import os
from pathlib import Path
import sys

from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction


class RecordCallback(CustomAction):
    def run(self, context, argv):
        with Path(sys.argv[1]).open("a", encoding="utf-8") as evidence:
            evidence.write(json.dumps({"pid": os.getpid(), "node": argv.node_name}) + "\n")
        return True


if __name__ == "__main__":
    if not AgentServer.register_custom_action("RecordCallback", RecordCallback()):
        raise RuntimeError("Could not register native test action")
    if not AgentServer.start_up(sys.argv[-1]):
        raise RuntimeError("Native AgentServer startup failed")
    AgentServer.join()
    AgentServer.shut_down()
