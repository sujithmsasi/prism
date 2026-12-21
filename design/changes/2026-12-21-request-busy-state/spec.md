# Spec: request busy state (D172)

- A1. While a request action runs, reading the request returns `working` with what PRISM is doing, who started it and when; other requests show no `working`.
- A2. A second action on the same request while one runs is refused at once (HTTP 409) with "PRISM is still working on this request", the action and who started it.
- A3. The action's own answer, and every read after it ends (also after a failure), has `working` empty, and the next action runs.
- A4. The request page shows "PRISM is still working on this request" with the action and who started it, keeps the buttons off, asks again until the work ends, then shows the new state.
- A5. After a refused action the page reads the request again, so it shows the latest state.
- A6. Sending queued changes with nothing queued and no note says there is nothing to send and that the changes are already done.
