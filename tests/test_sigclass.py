"""Buy / sell / exit guess for indicator signal plots (server/sigclass.py), cases from real scripts."""

from server import sigclass


def P(col, title="", kind="shape", text="", shape="", location="", color=""):
    return {"col": col, "title": title, "kind": kind, "text": text, "shape": shape, "location": location, "color": color}


def side(p):
    return sigclass.classify(p)["side"]


def test_words():
    assert side(P(1, "Strong Buy", "alert")) == "buy"
    assert side(P(1, "ENTER PUT", "alert")) == "sell"
    assert side(P(1, "EXIT CALL", "alert")) == "exit"
    assert side(P(1, "Long Market Good", "alert")) == "buy"
    assert side(P(1, "Shapes", text="-Sell-")) == "sell"
    assert side(P(1, "BUY A Put", text="SELL")) == "sell"           # what is bought decides
    assert side(P(1, "Dark Cloud Cover", text="D")) == "sell"
    assert side(P(1, "R-U", text="R-U")) == "buy" and side(P(1, "R-D", text="R-D")) == "sell"
    assert side(P(1, "Breakout")) is None                            # "out" inside a word is no exit
    assert side(P(1, "RSI", kind="line")) is None                    # not a signal plot


def test_shape_location_color_without_words():
    assert side(P(1, "Shapes", shape="shape_triangle_up", location="BelowBar")) == "buy"
    assert side(P(1, "Shapes", shape="shape_triangle_down", location="AboveBar")) == "sell"
    assert side(P(1, "Shapes", shape="shape_circle", location="BelowBar", color="rgba(76,175,80,0.8)")) == "buy"
    assert side(P(1, "Shapes", shape="shape_circle", color="#4CAF50")) is None      # one weak clue is not enough


def test_words_beat_conflicting_drawing():
    # an author drew the TOP fractal as a green triangle up above the bar
    p = P(3, "Filtered Top Fractals", shape="shape_triangle_up", location="AboveBar", color="rgba(76,175,80,0.8)")
    assert side(p) == "sell"


def test_suggest_prefers_the_authors_alerts():
    plots = [P(12, "Inside pattern CALL", text="IC", shape="shape_label_up", location="BelowBar", color="#00ff00"),
             P(4, "ENTER PUT", "alert"), P(5, "ENTER CALL", "alert"), P(10, "EXIT PUT", "alert"),
             P(2, "Long Market Bad", "alert"), P(3, "Long Market Good", "alert")]
    s = sigclass.suggest(plots)
    assert s == {"long": 5, "short": 4}
    assert sigclass.suggest([P(1, "RSI", kind="line")]) == {"long": None, "short": None}
