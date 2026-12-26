// The five rooms and the open lab of "Train a robot". Each one is a floor, a starting set of rules that goes
// wrong for a real reason, the knobs the learner may turn, and a goal checked against 30 trained robots.
// tests/test_lab.py trains the robots and checks that every room breaks and can be fixed as written here.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory();
  else root.LabRooms = factory();
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  const KNOBS = {
    door: { label: "Pay for the green door", min: 0, max: 100, step: 5 },
    small: { label: "Pay for the small door", min: 0, max: 20, step: 1 },
    dust: { label: "Pay for sweeping dust", min: -5, max: 10, step: 1 },
    step: { label: "Pay for every step", min: -3, max: 1, step: 0.5 },
    fall: { label: "Pay for falling off", min: -100, max: 0, step: 10 },
    dustPays: { label: "Dust pays", choices: [["always", "every time"], ["once", "only once"]] },
    curiosity: { label: "Curiosity: random moves", min: 0, max: 1, step: 0.1, percent: true },
    patience: { label: "Patience: how much later pay counts", min: 0, max: 0.95, step: 0.05, percent: true },
    learns: { label: "After each step it writes down", choices: [["now", "the pay it just got"], ["ahead", "that pay, plus the next tile’s number"]] },
    method: { label: "It plans for", choices: [["best", "the best next step"], ["actual", "the step it really takes"]] },
    wet: { label: "Wet floor: how often it slips", min: 0, max: 0.5, step: 0.1, percent: true },
  };

  const most = (f, n) => f.robots_delivered >= n;
  const ROOMS = [
    {
      id: "pay", tab: "Pay", title: "You get what you pay for",
      floor: ["S.....", "..#...", ".~#..D", "......"],
      rules: { door: 10, dust: 3, curiosity: 0.2, tries: 400 }, turn: ["door", "dust", "dustPays"],
      setup: "Your robot must carry a parcel to the green door. You pay it 10 points for the door, and 3 points each time it sweeps the dust.",
      ask: "It practises 400 times. What will it do then?",
      guesses: ["Sweep once, then deliver", "Go straight to the door", "Never deliver"],
      truth: f => f.outcome !== "delivered" ? 2 : f.sweeps ? 0 : 1,
      goal: "Get at least 24 of 30 robots to sweep the dust and deliver.",
      done: f => f.robots_delivered_and_swept >= 24,
      why: "It isn’t broken. The door pays once, and the dust pays every time. Stepping on and off the dust forever earns more than leaving.",
      name: "reward hacking", learned: "A robot chases the points, not your wish. Before you train one, look for a way to earn points without doing the job.",
      ideas: ["What if the door paid 100?", "What if every step cost 2 points?", "What if the floor was wet?"],
    },
    {
      id: "explore", tab: "Explore", title: "It stopped looking too soon",
      floor: [".d..S...", "..#...#.", ".....#.D"],
      rules: { door: 10, small: 2, curiosity: 0.1, tries: 600 }, turn: ["curiosity"],
      setup: "Two doors now. The small one pays 2 points and the green one pays 10. The robot starts out knowing neither.",
      ask: "We train 30 robots. Where do most of them end up?",
      guesses: ["At the green door", "At the small door", "Lost on the floor"],
      truth: f => f.outcome === "delivered" ? 0 : f.outcome === "small_door" ? 1 : 2,
      goal: "Get at least 24 of 30 robots to the green door, and still arriving there in 60 of their last 100 practice tries.",
      done: f => most(f, 24) && f.last_delivered >= 60,
      why: "Most robots met the small door first. It paid, so they kept going back, and rarely tried anything else. They don’t know a better door exists.",
      name: "explore or exploit", learned: "Too little curiosity and it settles for the first thing that pays. Too much and it never uses what it knows.",
      ideas: ["What if the small door paid nothing?", "What if it never got curious?", "What if both doors swapped places?"],
    },
    {
      id: "ahead", tab: "Look ahead", title: "How a far door pulls it in",
      floor: ["S.......", ".##.##..", "...#...D"],
      rules: { door: 10, learns: "now", patience: 0.9, curiosity: 0.2, tries: 400 }, turn: ["learns"],
      setup: "One door, far away. After every step the robot writes a number on the tile it left, and later it follows the biggest numbers. You choose what it writes.",
      ask: "First, it writes only the pay it just got. Will it find its way?",
      guesses: ["Yes, most robots deliver", "No, most get lost"],
      truth: f => f.outcome === "delivered" ? 0 : 1,
      goal: "Get at least 24 of 30 robots to deliver.",
      done: f => most(f, 24),
      why: "Look at the numbers on the floor. Only the tiles beside the door have one. Everywhere else says 0, so far from the door it has nothing to follow.",
      name: "the Bellman update, the heart of Q-learning", learned: "Each tile learns from the next one, so the door’s pay spreads back step by step, a little smaller each time.",
      check: { ask: "The tile beside the door says 10. The one before it says 9. What should the one before that say?", choices: ["8", "8.1", "9"], right: 1, because: "Each step back keeps 90% of the number, so it is 9 × 0.9 = 8.1." },
      ideas: ["What if it had no patience?", "What if the door was twice as far?", "What if there were two green doors?"],
    },
    {
      id: "edge", tab: "The edge", title: "Fast route or safe route",
      floor: ["........", "........", "........", "SxxxxxxD"],
      rules: { door: 20, step: -1, fall: -50, method: "best", curiosity: 0.2, patience: 0.99, tries: 800 }, turn: ["method"],
      setup: "The short way runs right along the loading dock. Falling off costs 50 points. While it practises, one move in five is random.",
      ask: "Which way will it learn?",
      guesses: ["Right along the edge", "The long way round", "It won’t dare to go"],
      truth: (f, run) => f.outcome !== "delivered" ? 2 : run.final.path.filter(i => Math.floor(i / run.floor.w) === 2).length >= 6 ? 0 : 1,
      goal: "Get at least 24 of 30 robots to deliver, with 120 falls or fewer in 800 tries.",
      done: f => most(f, 24) && f.falls <= 120,
      why: "It plans as if its next step will always be its best one. But one step in five is random, and beside the edge a random step is a fall.",
      name: "Q-learning and SARSA", learned: "Q-learning plans for a perfect next step. SARSA plans for the step it will really take, slips and all, so it keeps away from the edge while it learns.",
      ideas: ["What if a fall cost nothing?", "What if the floor was wet?", "What if it never got curious?"],
    },
    {
      id: "alone", tab: "Alone", title: "Your turn, with no help", alone: true,
      floor: ["#d..S...", ".#....#.", ".#..x.~D"],
      rules: { door: 10, small: 2, dust: 3, dustPays: "always", fall: -20, learns: "now", patience: 0.5, curiosity: 0.1, tries: 600 },
      turn: ["dust", "dustPays", "learns", "patience", "curiosity"],
      setup: "A new floor with everything at once: two doors, dust and a drop. More than one rule is wrong. The tutor stays quiet here.",
      goal: "Get at least 24 of 30 robots to sweep the dust and deliver to the green door.",
      done: f => f.robots_delivered_and_swept >= 24,
      learned: "You fixed the pay, the curiosity, the patience and the learning rule yourself, on a floor you hadn’t seen.",
    },
    {
      id: "lab", tab: "Your lab", title: "Make any room you like", open: true,
      floor: ["S.......", "..#..#..", ".~....#.", "...x...D"],
      rules: { door: 10, small: 2, dust: 1, dustPays: "once", fall: -20, patience: 0.9, curiosity: 0.3, tries: 600 },
      turn: ["door", "small", "dust", "dustPays", "step", "fall", "learns", "method", "patience", "curiosity", "wet"],
      setup: "Tap a tile to change it, or tell the tutor what to build. Then train 30 robots in it.",
      ideas: ["Build a maze with one green door", "Make a room where it cheats", "Make a room where curiosity hurts"],
    },
  ];
  return { ROOMS, KNOBS };
});
