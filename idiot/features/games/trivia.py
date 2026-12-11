"""Pure logic for Trivia -- pick a random question, check an answer. No
discord.py, no Redis; commands.py resolves the whole thing in a single
interaction response (no View needed, see views.py's module docstring).
"""
import random
from dataclasses import dataclass

from .config import TRIVIA_REWARD_BY_DIFFICULTY


@dataclass
class TriviaQuestion:
    question: str
    choices: list
    correct_index: int
    difficulty: str

    def reward(self) -> int:
        return TRIVIA_REWARD_BY_DIFFICULTY[self.difficulty]


# Structural content -- the question bank itself, not a simple tunable
# number, so it lives here rather than in config.py's env vars.
TRIVIA_QUESTIONS = [
    TriviaQuestion("What planet is known as the Red Planet?", ["Venus", "Mars", "Jupiter", "Saturn"], 1, "easy"),
    TriviaQuestion("How many continents are there on Earth?", ["5", "6", "7", "8"], 2, "easy"),
    TriviaQuestion("What is the largest ocean on Earth?", ["Atlantic", "Indian", "Arctic", "Pacific"], 3, "easy"),
    TriviaQuestion("What gas do plants absorb from the atmosphere?", ["Oxygen", "Carbon dioxide", "Nitrogen", "Hydrogen"], 1, "easy"),
    TriviaQuestion("How many legs does a spider have?", ["6", "8", "10", "12"], 1, "easy"),
    TriviaQuestion("What is the freezing point of water in Celsius?", ["0", "32", "100", "-10"], 0, "easy"),
    TriviaQuestion("Which animal is known as the King of the Jungle?", ["Tiger", "Elephant", "Lion", "Gorilla"], 2, "easy"),
    TriviaQuestion("What color do you get by mixing blue and yellow?", ["Purple", "Green", "Orange", "Brown"], 1, "easy"),
    TriviaQuestion("How many days are in a leap year?", ["364", "365", "366", "367"], 2, "easy"),
    TriviaQuestion("What is the capital of France?", ["Berlin", "Madrid", "Paris", "Rome"], 2, "easy"),
    TriviaQuestion("Which planet is closest to the sun?", ["Venus", "Mercury", "Earth", "Mars"], 1, "medium"),
    TriviaQuestion("Who wrote the play 'Romeo and Juliet'?", ["Charles Dickens", "William Shakespeare", "Mark Twain", "Jane Austen"], 1, "medium"),
    TriviaQuestion("What is the chemical symbol for gold?", ["Go", "Gd", "Au", "Ag"], 2, "medium"),
    TriviaQuestion("In what year did World War II end?", ["1943", "1944", "1945", "1946"], 2, "medium"),
    TriviaQuestion("What is the smallest prime number?", ["0", "1", "2", "3"], 2, "medium"),
    TriviaQuestion("Which country is home to the kangaroo?", ["South Africa", "Australia", "Brazil", "India"], 1, "medium"),
    TriviaQuestion("What is the largest organ in the human body?", ["Heart", "Liver", "Skin", "Lungs"], 2, "medium"),
    TriviaQuestion("How many strings does a standard guitar have?", ["4", "5", "6", "7"], 2, "medium"),
    TriviaQuestion("What is the tallest mountain in the world?", ["K2", "Kilimanjaro", "Everest", "Denali"], 2, "medium"),
    TriviaQuestion("Which language has the most native speakers worldwide?", ["English", "Hindi", "Mandarin Chinese", "Spanish"], 2, "medium"),
    TriviaQuestion("What is the powerhouse of the cell?", ["Nucleus", "Ribosome", "Mitochondria", "Golgi apparatus"], 2, "hard"),
    TriviaQuestion("Who developed the theory of general relativity?", ["Isaac Newton", "Niels Bohr", "Albert Einstein", "Max Planck"], 2, "hard"),
    TriviaQuestion("What is the rarest blood type in humans?", ["O negative", "AB negative", "B negative", "A negative"], 1, "hard"),
    TriviaQuestion("Which element has the atomic number 1?", ["Helium", "Hydrogen", "Lithium", "Oxygen"], 1, "hard"),
    TriviaQuestion("What year was the United Nations founded?", ["1943", "1945", "1948", "1950"], 1, "hard"),
    TriviaQuestion("What is the currency of Japan?", ["Won", "Yuan", "Yen", "Ringgit"], 2, "hard"),
    TriviaQuestion("Which programming paradigm treats computation as the evaluation of mathematical functions?", ["Object-oriented", "Procedural", "Functional", "Imperative"], 2, "hard"),
    TriviaQuestion("What is the speed of light in a vacuum, approximately (km/s)?", ["150,000", "300,000", "3,000,000", "30,000"], 1, "hard"),
    TriviaQuestion("Who painted the ceiling of the Sistine Chapel?", ["Leonardo da Vinci", "Raphael", "Michelangelo", "Donatello"], 2, "hard"),
    TriviaQuestion("What is the longest river in the world?", ["Amazon", "Nile", "Yangtze", "Mississippi"], 1, "hard"),
]


def pick_question() -> TriviaQuestion:
    return random.choice(TRIVIA_QUESTIONS)
