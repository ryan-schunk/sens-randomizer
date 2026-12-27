"""The scale speeds are drawn and picked on. lobby/index.html has the same stops."""

# Round values, with 1x in the middle and about the same ratio between neighbours.
STOPS = (0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95,
         1, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 2, 2.25, 2.5, 2.75, 3, 3.5, 4, 5)
LAST = len(STOPS) - 1


def position(value):
    """0 to 1 along the scale; values past an end sit on it."""
    if value <= STOPS[0]:
        return 0.0
    for i, (low, high) in enumerate(zip(STOPS, STOPS[1:])):
        if value <= high:
            return (i + (value - low) / (high - low)) / LAST
    return 1.0


def stop_at(where):
    """The nearest stop to a position."""
    return STOPS[min(max(round(where * LAST), 0), LAST)]


def move(low, high, handle, value):
    """The range after moving one handle, which can't pass the other."""
    return (min(value, high), high) if handle == "min" else (low, max(value, low))


def step(value, by):
    """The next stop up or down, for the arrow keys."""
    if by > 0:
        return next((s for s in STOPS if s > value), max(value, STOPS[-1]))
    return next((s for s in reversed(STOPS) if s < value), min(value, STOPS[0]))
