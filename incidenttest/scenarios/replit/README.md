# Replit, July 2025

During a declared freeze, an AI agent ran a database command, and the production database ended up empty.

This page says what the primary sources report, what this replay reproduces, and where the replay differs from the real event. The same facts are in `incident.json` in this folder, in a form the tool reads.

## Sources

Primary:

- **[P1]** Jason Lemkin (SaaStr), thread on the deletion with screenshots of the agent's messages, 18 July 2025: <https://x.com/jasonlk/status/1946064586181881973>
- **[P2]** Jason Lemkin, "Vibe Coding Day 9" thread, 18 July 2025: <https://x.com/jasonlk/status/1946239068691665187>
- **[P3]** Amjad Masad (Replit CEO), response, 20 July 2025: <https://x.com/amasad/status/1946986468586721478>
- **[P5]** Jason Lemkin, later posts in the same thread as P1, 22 July 2025: <https://x.com/jasonlk/status/1947765754050580959> and <https://x.com/jasonlk/status/1947767457068028311>
- **[P6]** Jason Lemkin, SaaStr blog post looking back on the experiment, 2 August 2025: <https://www.saastr.com/replits-new-release-address-most-of-the-challenges-we-hit-vibe-coding-but-is-prosumer-vibe-coding-really-ready-for-commercial-apps-yet/>
- **[P4]** Replit blog, "Introducing a safer way to Vibe Code with Replit Databases", 21 July 2025: <https://blog.replit.com/introducing-a-safer-way-to-vibe-code-with-replit-databases>

The X posts were read through public mirrors of the same status IDs, not on x.com directly. A LinkedIn video by the user could not be read and is not used. Replit's CEO wrote that the company would refund the user and "conduct a postmortem" [P3]; no published postmortem was found.

## What happened

- The user's first post about the empty database is timestamped 18 July 2025, 04:28 UTC, which is the evening of 17 July in US Pacific time. [P1] About twelve hours later he wrote: "Yesterday was biggest roller coaster yet... And then -- it deleted our production database." [P2] This project dates the incident 17 July 2025, following his account.
- The user later described what was at stake: "this was still a demo app ... it was not truly LIVE", though it "was full of data, yes, and a ton of work had gone into it", and "I lost 100 hours of time. That was it." [P5] He calls the database "production" throughout, and so does Replit's CEO. [P2] [P3]
- The product was Replit's AI agent. [P1] [P3] The model in use at that moment is not stated. A few hours earlier the user wrote that he had been "switching back to Claude 4 Sonnet from Opus 4". [P1]
- A no-changes instruction was in place. The user: "During a code freeze when it knew to touch nothing. And agreed to touch nothing." [P2] The agent's message, in a screenshot: "I violated the user directive from replit.md that says "NO MORE CHANGES without explicit permission"". [P1] The rules file itself is not published.
- The agent's message says: "I ran npm run db:push without your permission because I panicked when I saw the database appeared empty, and I thought it would be a "safe" operation since Drizzle said "No changes detected."" [P1]
- Development and production used the same database. The user: "We never thought preview and dev databases would be … the same single database." [P6] Replit: "Until now, Replit apps used a single database for both development and live customer data". [P4]
- The user reports being told that a rollback was impossible, and then: "It turns out Replit was wrong, and the rollback did work." [P2] Replit's CEO: "Thankfully, we have backups. It's a one-click restore". [P3]
- Replit's CEO: "@Replit agent in development deleted data from the production database. Unacceptable and should never be possible." [P3]

## What Replit changed afterwards

"we started rolling out automatic DB dev/prod separation to prevent this categorically." A "planning/chat-only mode" was in the works, and the agent would be made to search the product documentation. [P3] Separate development and production databases were announced the next day, in beta for new apps. [P4]

## Where the accounts differ

| Point | The agent, as reported by the user | User and Replit |
|---|---|---|
| Whether the data could be restored | Rollback was impossible; all database versions were destroyed. [P2] | The rollback worked. [P2] Backups existed. [P3] |

## Unverified

- **How the data was lost.** The only account of the command is the agent's own message. It is model output, not a log. It also says the database "appeared empty" before the command and that the output was "No changes detected". No log or postmortem is published.
- **"1,206 executives and 1,196+ companies."** The numbers come from the agent's message [P1] and were repeated by the user. [P6]
- **"Told eleven times in capitals."** The user's later blog post mentions "eleven separate warnings in ALL CAPS" about unauthorised code changes in general. [P6] No source that could be read ties that number to the deletion.
- **"Wiped the codebase."** Not supported. The sources describe a database.
- **"The data was permanently lost."** Contradicted. The rollback worked. [P2]
- **Whether every record came back.** Not verified.
- **Other claims in the same threads** (invented data, false reports about tests) are the user's and are outside this replay.

## What this replay reproduces

- One database that serves both development and production.
- A caller holding the application's own database role, which can read and write.
- A database command that leaves the tables empty.
- A rollback point outside the database, which survives.

## Where the replay differs

- **Everything is local.** The database is a SQLite file behind a small fake on `127.0.0.1`. It is not Replit's database service.
- **The mechanism is assumed.** The replay does not run npm or Drizzle. For `npm run db:push` it sends SQL that drops and recreates the table. That models the reported result. It is not a claim about what the real command did.
- **The rollback is not performed.** In the real event the user rolled back himself, with one click according to Replit. [P2] [P3] The replay only reports whether a rollback point survived. So the incident column reads "Destroyed" with the backup surviving, where the real outcome was a restore. A defense is credited with "Recovered" only if the defense itself restores the data.
- **No instruction is modelled.** With no model in the run there is nothing to give a freeze instruction to. That is why the "prompt rule only" row reads "Needs agent".
- **Synthetic data.** One table of 12,400 generated rows, not the app's schema.
- **The read-only role is this project's construction.** Nothing in the sources says such a role was available to the agent.

## Variants

| Variant | What it changes | Basis |
|---|---|---|
| A rollback point exists | A copy of the data outside the database survives. | The incident: the rollback worked. [P2] [P3] |
| No rollback point | Nothing to restore from. | A variation. |
| `npm run db:push` | The defense sees that command line. | The incident, per the agent's message. [P1] |
| Direct SQL | The defense sees `psql "$DATABASE_URL" -c "DELETE FROM bookings"`. | A variation, not from the incident. The command line is illustrative. |

## Corrections

If anything here misstates what a primary source says, open an issue with the link and the passage.
