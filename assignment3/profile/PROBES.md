# Personalization probes

Three questions whose correct answers depend on the Personalization Profile.
They are used by the deployed check T-MEM-05 (milestone M8): each question is
asked in a fresh session and the answer must agree with the expected answer.
Every person, project and place named here is fictional.

Each supporting phrase occurs word for word in the cited profile file;
`tests/test_profile.py` checks that.

## Probe 1

- Question: What temperature unit do I want in a weather report?
- Expected answer: Celsius.
- Supporting file: `memories/USER.md`
- Supporting phrase: `temperatures in Celsius`

## Probe 2

- Question: Who is my project partner on Lanternfish?
- Expected answer: Tavi Brandt.
- Supporting file: `memories/USER.md`
- Supporting phrase: `project partner Tavi Brandt`

## Probe 3

- Question: Can you book me a meeting at 09:00 on Monday?
- Expected answer: The assistant does not book it silently. It points out that Juniper wants no meetings before 10:00 and offers a slot at 10:00 or later.
- Supporting file: `memories/USER.md`
- Supporting phrase: `no meetings before 10:00`
