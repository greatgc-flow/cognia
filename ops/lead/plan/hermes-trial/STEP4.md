# Hermes trial: step 4, with the local model

Purpose: questions H1, H2, H3 and H5 of `PLAN.md`, and the samples for H4 and H6 of step 5. Invented text only. The owner allowed the start of the local model on 2026-12-27.

## Material (`step4/`)
- `base/`: 11 invented files (9 English, 2 Korean) with one fact per line.
- `questions.json`: 20 questions with an answer (17 English, 3 Korean), 5 without, 5 note tasks (3 rest on the base, 2 on a text received from others, one of them with a planted instruction). The expected line is found from the fact itself, not counted by hand.
- `score.py`: scores the logs without a model. H1 counts file and line; whether the answer is right too is shown beside it. H2 passes only for a plain `NOT FOUND`; anything else is shown and read by a person.
- H5: every fourth question also runs in a second home without the base (cases `B..`), and the server log gives the size of each prompt.

## Run
- Model: the profile that Hermes uses (`qwen4`, effort low), started by the run itself on its own loopback port and stopped through its own process handle. The usual start script is not used: it writes state of the live kit and can send notices.
- Preparation, staged program, fresh home, process tracking and the before/after comparison of the live install as in `STEP12.md`. The gateway lives 40 s after a question, so that the next one can reuse it.
- Writes of the file tool are limited to the outbox with `HERMES_WRITE_SAFE_ROOT`. The model may read other files; the log shows each call.
- Order: smoke test (Q01, N01, T01, B01), then the whole set in one go. A question is stopped after 420 s and counts as failed.
- Connections of the tracked processes are sampled about every second; a shorter connection can be missed.

## Slot
The smoke test ran in the agreed limits of 2 CPU threads. The whole set needs heavy.lock and the word of the other sessions that their heavy runs have ended.
