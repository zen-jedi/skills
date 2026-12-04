"""New, owner-held numerical, collection and text regression cases for the release."""

from collections import namedtuple

Case = namedtuple("Case", "module function original mutation defect control")
SOURCES = {
    "more": ("more-itertools/more-itertools", "v10.5.0", "4998a257373f36e91edef7324572ed8df10f39d1", "."),
    "boltons": ("mahmoud/boltons", "24.1.0", "5aed99eb066f563fbad2231498492df8403a643d", "."),
    "networkx": ("networkx/networkx", "networkx-3.4.2", "2acf1590f82757c01a57b81b8c5dfb79e60aa416", "."),
}
M = "more_itertools.recipes"
B = "boltons.strutils"
N = "networkx.classes.function"
CASES = {
    "more": [
        Case(
            M, "take", "islice(iterable, n)", "islice(iterable, n + 1)", ("f(2, [1,2,3])", [1, 2]), ("f(4, [1])", [1])
        ),
        Case(M, "nth", "None), default)", "None), None)", ("f([], 2, 17)", 17), ("f([1,8], 1)", 8)),
        Case(
            M,
            "all_equal",
            "groupby(iterable, key)",
            "groupby(iterable)",
            ("f(['a','A'], str.lower)", True),
            ("f([2,2])", True),
        ),
        Case(
            M,
            "ncycles",
            "tuple(iterable), n)",
            "tuple(iterable), n + 1)",
            ("list(f([1], 2))", [1, 1]),
            ("list(f([], 3))", []),
        ),
        Case(
            M,
            "powerset",
            "range(len(s) + 1)",
            "range(len(s))",
            ("list(f([1]))", [[], [1]]),
            ("[list(v) for v in f([1,2]) if len(v)==1]", [[1], [2]]),
        ),
        Case(M, "polynomial_eval", "reversed(range(n))", "range(n)", ("f([2,3], 4)", 11), ("f([2,3], 1)", 5)),
        Case(M, "polynomial_derivative", "range(1, n)", "range(n - 1)", ("f([2,3,4])", [4, 3]), ("f([8])", [])),
    ],
    "boltons": [
        Case(
            B,
            "camel2under",
            "camel_string).lower()",
            "camel_string)",
            ("f('RedBoat')", "red_boat"),
            ("f('red')", "red"),
        ),
        Case(
            B,
            "under2camel",
            "w.capitalize() or '_'",
            "w.capitalize()",
            ("f('red__boat')", "Red_Boat"),
            ("f('red_boat')", "RedBoat"),
        ),
        Case(B, "a10n", "len(string[1:-1])", "len(string[1:])", ("f('abcd')", "a2d"), ("f('hi')", "hi")),
        Case(
            B,
            "indent",
            "if key(line) else",
            "if line else",
            ("f('a','>',key=lambda x: False)", "a"),
            ("f('a','>')", ">a"),
        ),
        Case(
            "boltons.mathutils",
            "clamp",
            "min(max(x, lower), upper)",
            "max(x, lower)",
            ("f(10, 1, 5)", 5),
            ("f(3, 1, 5)", 3),
        ),
        Case(
            "boltons.mathutils",
            "ceil",
            "bisect.bisect_left",
            "bisect.bisect_right",
            ("f(4,[2,4,8])", 4),
            ("f(3,[2,4,8])", 4),
        ),
        Case(
            "boltons.mathutils",
            "floor",
            "bisect.bisect_right",
            "bisect.bisect_left",
            ("f(4,[2,4,8])", 4),
            ("f(3,[2,4,8])", 2),
        ),
    ],
    "networkx": [
        Case(N, "density", "d *= 2", "d *= 1", ("f(nx.path_graph(2))", 1.0), ("f(nx.empty_graph(2))", 0)),
        Case(
            N,
            "degree_histogram",
            "max(counts) + 1",
            "max(counts)",
            ("f(nx.path_graph(3))", [0, 2, 1]),
            ("f(nx.Graph())", []),
        ),
        Case(
            N,
            "all_neighbors",
            "chain(graph.predecessors(node), graph.successors(node))",
            "graph.successors(node)",
            ("list(f(nx.DiGraph([(1,2)]),2))", [1]),
            ("list(f(nx.path_graph(2),0))", [1]),
        ),
        Case(
            N,
            "non_neighbors",
            " - {node}",
            "",
            ("sorted(f(nx.empty_graph(2),0))", [1]),
            ("sorted(f(nx.Graph([(0,0)]),0))", []),
        ),
        Case(
            N,
            "is_weighted",
            "return all(weight in data",
            "return any(weight in data",
            ("f(nx.Graph([(0,1,{'weight':2}),(1,2,{})]))", False),
            ("f(nx.Graph([(0,1,{'weight':2})]))", True),
        ),
        Case(
            N,
            "is_negatively_weighted",
            "return weight in data and data[weight] < 0",
            "return weight in data and data[weight] <= 0",
            ("f(nx.Graph([(0,1,{'weight':0})]),edge=(0,1))", False),
            ("f(nx.Graph([(0,1,{'weight':2})]),edge=(0,1))", False),
        ),
    ],
}
