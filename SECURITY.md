# Security

JobPilot handles personal data (resumes, contact details) and can fill job application forms, so please report
problems privately: open a GitHub security advisory on this repository rather than a public issue.

Especially relevant:
- any way to submit an application without a matching, unused human approval
- personal data written outside the user's workspace, or committed by default
- the local dashboard (127.0.0.1) accepting requests from other origins
- prompt injection from job postings that changes what gets submitted

Secrets (API keys, tokens) are read from environment variables only and never written to config or logs.
