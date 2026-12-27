"""The street (#315): one world, five places, and a desk that carries through all of them."""

import itertools

import pytest

from src.schemas import StreetLife, StreetPaper, StreetSet
from src.street import engine

WORLD = engine.world()


def life_at(place: str, owed: list[str] = ()) -> StreetLife:
    life = StreetLife(user="ann", place=place)
    engine.enter(life, place)
    life.owed = list(owed)
    return life


def desks(life: StreetLife):
    """Every desk that fits, without the order: nothing has fallen off, so it doesn't matter."""
    papers, short = engine.shelf(life), "short" in engine.open_settings(life)
    ways = [[None, StreetPaper(id=p)] + ([StreetPaper(id=p, short=True)] if short and engine.item(p).short else []) for p in papers]
    for one in itertools.product(*ways):
        desk = [p for p in one if p]
        if sum(map(engine.size, desk)) <= WORLD.room:
            yield desk


def solved(life: StreetLife, sets: StreetSet) -> bool:
    return any(all(r["right"] for r in engine.day(life.model_copy(update={"desk": d, "sets": sets}))) for d in desks(life))


BEST = StreetSet(lost="look", post="apart", guard="lock")


def best(place: str) -> StreetSet:
    opens = engine.open_settings(life_at(place))
    return StreetSet(**{k: getattr(BEST, k) for k in StreetSet.model_fields if k in opens})


def test_every_word_the_world_points_at_exists():
    facts, items, moments = set(WORLD.facts), {i.id for i in WORLD.items}, {m.id for m in WORLD.moments}
    for i in WORLD.items:
        assert set(i.facts) <= facts and set(i.short) < set(i.facts) | {""}
    for m in WORLD.moments:
        assert set(m.needs) <= facts and (not m.does or m.does in {i.does for i in WORLD.items})
    for c in WORLD.chapters:
        assert {*c.brings, *(s.partition(":")[0] for s in c.start)} <= items and set(c.lays) <= set(c.brings) and set(c.moments) <= moments


@pytest.mark.parametrize("place", [c.id for c in WORLD.chapters])
def test_each_first_day_goes_wrong_and_can_be_put_right(place):
    life = life_at(place)
    assert not all(r["right"] for r in engine.day(life))
    assert solved(life, best(place))


@pytest.mark.parametrize("place", [c.id for c in WORLD.chapters][1:])
def test_a_place_stays_solvable_whoever_comes_back_from_before(place):
    for c in WORLD.chapters[:[c.id for c in WORLD.chapters].index(place)]:
        for m in c.moments:
            assert solved(life_at(place, [m]), best(place)), m


def test_no_place_can_be_solved_without_its_own_idea():
    # The desk: too much on it fails, and in the back room so do full papers only.
    room = life_at("backroom")
    full = [d for d in desks(room) if not any(p.short for p in d)]
    assert not any(all(r["right"] for r in engine.day(room.model_copy(update={"desk": d}))) for d in full)
    short = [d for d in desks(room) if all(p.short for p in d if engine.item(p.id).short)]
    assert not any(all(r["right"] for r in engine.day(room.model_copy(update={"desk": d}))) for d in short)
    # The bank and the post: a perfect desk is not enough.
    assert not solved(life_at("bank"), StreetSet()) and not solved(life_at("bank"), StreetSet(lost="leave"))
    assert not solved(life_at("post"), StreetSet()) and not solved(life_at("post"), StreetSet(guard="told"))
    assert solved(life_at("post"), StreetSet(guard="lock")) and solved(life_at("post"), StreetSet(post="apart"))


def test_the_oldest_paper_falls_off_a_full_desk():
    life = life_at("backroom")
    assert life.desk[0].id == "house" and "house" not in [p.id for p in engine.lying(life.desk)]
    tom = engine.live(life, "tom-1")
    assert not tom["right"] and tom["lost"] == 40 and "House rules" in tom["why"]


def test_what_the_learner_leaves_on_the_desk_is_there_in_the_next_place():
    life = life_at("counter")
    engine.checked(life, [StreetPaper(id="greta")], StreetSet())
    engine.keep(life, engine.day(life))
    engine.enter(life, "backroom")
    assert [p.id for p in life.desk] == ["greta", "nia", "sami"]
    engine.enter(life, "counter")
    engine.enter(life, "backroom")
    assert [p.id for p in life.desk] == ["greta", "nia", "sami"]  # a second visit brings nothing


def test_who_left_unhappy_comes_back_in_the_next_place_and_leaves_it_when_served():
    life = life_at("counter")
    assert engine.keep(life, engine.day(life)) is False and life.owed == ["greta-1", "omar-1"]
    engine.enter(life, "backroom")
    assert engine.today(life)[0] == "greta-1"
    engine.checked(life, [StreetPaper(id="house"), StreetPaper(id="greta", short=True), StreetPaper(id="nia"), StreetPaper(id="sami", short=True)], StreetSet())
    day = engine.day(life)
    assert day[0]["steps"][0]["text"] == engine.moment("greta-1").back
    assert engine.keep(life, day) is True and life.owed == ["omar-1"] and life.done == ["backroom"]


def test_jumping_ahead_is_open_and_brings_a_desk():
    life = life_at("post")
    assert {"house", "till", "letter"} <= {p.id for p in life.desk} and set(engine.shelf(life)) == {i.id for i in WORLD.items}


def test_a_setting_or_paper_that_is_not_here_yet_is_refused():
    life = life_at("counter")
    for desk, sets in (([StreetPaper(id="till")], StreetSet()), ([StreetPaper(id="greta", short=True)], StreetSet()),
                       ([StreetPaper(id="house")] * 2, StreetSet()), ([], StreetSet(lost="look"))):
        with pytest.raises(ValueError):
            engine.checked(life, desk, sets)


def test_a_look_in_the_bank_book_needs_its_manual_on_the_desk():
    life = life_at("bank")
    life.sets = StreetSet(lost="look")
    assert engine.live(life, "elif-1")["cause"] == "twice"
    life.desk = [StreetPaper(id="till"), StreetPaper(id="ledger")]
    assert all(r["right"] for r in engine.day(life))
