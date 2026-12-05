# Progress streaming

Read the `events_url` from the job submission and connect over loopback. The stream uses `text/event-stream`, named events, JSON data and stable IDs of the form `job-uuid:sequence`. It sends an initial comment and heartbeat comments while the job remains active. The default heartbeat interval is 15 seconds, the replay batch size is 100 and the process limit is 20 open streams. Excess streams return HTTP 429.

```powershell
curl.exe -N http://127.0.0.1:8000/api/v1/jobs/JOB_UUID/events
curl.exe -N -H "Last-Event-ID: JOB_UUID:4" http://127.0.0.1:8000/api/v1/jobs/JOB_UUID/events
```

The server replays events after the supplied sequence, then continues reading newer rows from the same durable log. Every read releases its connection before streaming or sleeping. The stream closes after delivering the terminal event. At-least-once delivery is possible across reconnects. Clients should persist the last processed ID and deduplicate by ID. A malformed or cross-job ID returns 400. SSE disconnects release connection slots and leave execution running.

Events expose state, stage, safe status messages and bounded metadata such as attempt counts or reserved cost estimates. Read detailed validated artifacts from the result URL. System prompts, provider response bodies and token fragments are outside the SSE contract.
