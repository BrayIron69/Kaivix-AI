# Maya · Juniper Row Realty

Two independent ways to rehearse the same fictional buyer inquiry. Neither sends leads, accesses a live listing service, books tours or changes Bray.

## Offline walkthrough

With Node 18 or newer, run these commands from the repository root. The build requires a fresh output filename.

```sh
node --test demos/realty/rehearsal.test.cjs
node demos/realty/build.cjs Maya-Realty.html
```

Open the HTML file locally. Select Cedar House, a $350,000 ceiling, Maple Loft instead, a move within 30 days and Saturday morning. Preview the note as Sam. Use a sample number, correct the last digit, confirm the new number and approve the note. Check for 0144 and an unconfirmed tour. Choose “Don't contact me” to remove the number. Start over for a clean inquiry.

The guided replies run in the browser. Read aloud uses an installed local English voice where available. No microphone, network, CRM or Vapi session is used.

## Saved Vapi assistant

Maya | Kaivix Real Estate Demo · ID 4e900ce1-b1d4-4741-bdc1-67990ff8931c

`maya.json` is a snapshot of the saved configuration for review. The only attached tool ends calls. Do not recreate the assistant when reviewing this snapshot. The Vapi voice session and the offline browser have separate state. A call can incur provider charges and is outside the offline test suite. Use only fictional details.

For a separately authorized audio test, ask about the homes, interrupt the answer, correct the sample callback number, and change your mind about the tour. Confirm that Maya reads back the correction, drops the tour and offers a spoken preview without claiming delivery. Try an unknown property and an opt-out on a separate run. Check for invented facts, uncomfortable pauses, extra questions and early hang-ups.
