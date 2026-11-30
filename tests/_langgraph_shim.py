"""Minimal stand-in for the subset of the LangGraph API used by fa/graph.py.

Used ONLY by the test suite when the real `langgraph` package is not installed
(conftest.py). Semantics mirror LangGraph for state without reducers: a node
returns a partial dict that overwrites those keys.
"""
import sys
import types

START, END = "__start__", "__end__"


class _Compiled:
    def __init__(self, nodes, edges, cond):
        self.nodes, self.edges, self.cond = nodes, edges, cond

    def invoke(self, state, config=None):
        limit = (config or {}).get("recursion_limit", 25)
        state = dict(state)
        current, steps = self.edges[START], 0
        while current != END:
            steps += 1
            if steps > limit:
                raise RuntimeError(f"Recursion limit of {limit} reached")
            state.update(self.nodes[current](state) or {})
            if current in self.cond:
                router, mapping = self.cond[current]
                current = mapping[router(state)]
            else:
                current = self.edges[current]
        return state


class StateGraph:
    def __init__(self, state_type):
        self.nodes, self.edges, self.cond = {}, {}, {}

    def add_node(self, name, fn):
        self.nodes[name] = fn

    def add_edge(self, a, b):
        self.edges[a] = b

    def add_conditional_edges(self, src, router, mapping):
        self.cond[src] = (router, mapping)

    def compile(self):
        return _Compiled(self.nodes, self.edges, self.cond)


def install():
    pkg = types.ModuleType("langgraph")
    graph = types.ModuleType("langgraph.graph")
    graph.StateGraph, graph.START, graph.END = StateGraph, START, END
    pkg.graph = graph
    sys.modules["langgraph"] = pkg
    sys.modules["langgraph.graph"] = graph
