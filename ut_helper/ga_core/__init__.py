"""GA Core: minimal agent runtime inspired by GenericAgent.

Design credit: GenericAgent (https://github.com/lsdefine/GenericAgent), MIT.
This is a trimmed re-implementation focused on:
  - Agent loop (perceive -> reason -> act -> reflect)
  - Layered memory L0-L4
  - Reflection / skill evolution
  - Pluggable LLM core
  - Atomic tool registry
"""
