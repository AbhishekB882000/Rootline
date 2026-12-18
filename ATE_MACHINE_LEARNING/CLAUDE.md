# EV Charger ATE: standing instructions

This project is a Python Automated Test Equipment (ATE) for AC EV chargers (3.3, 7.4, 11, 22 kW).
All agreed decisions are in the specification, which is loaded with this file:

@ATE_SPEC.md

## How to work on this project

1. Treat `ATE_SPEC.md` as settled. Do not ask again about anything it already answers.
2. Apply the spec to every request, even when the request does not mention it. Example: any new script that talks to a device uses the common connection layer, time limits, retries and safe state.
3. When something is listed under "Open items", do not ask. Use the default written there, keep the value in the settings file, and mention it in one line at the end of the reply.
4. When something is missing from the spec, choose the simplest option that fits it, implement it, and record the choice under "Assumptions" in the spec.
5. Ask only when:
   - a request contradicts a rule in the spec and does not clearly say it is a change, or
   - a wrong guess could damage hardware or hurt someone.
   Ask one question at a time, then write the answer into the spec so it is never asked again.
6. When the user gives a change, update the code, the spec, the tests and the spec's change log together. The newest instruction wins.

## Rules that must never be broken

- Pass/fail comes only from fixed limits in code and settings. Never from ML or an LLM.
- ML or an LLM never controls hardware directly.
- Every wait has a time limit. No step can block forever.
- Every exit path, including exceptions and user cancel, ends in the safe state (spec section 6).
- Never report PASS without the proof the spec requires. Use NOT_VERIFIED, NOT_TESTED or ATE_ERROR.
- Never hide a failure by silently retrying with another method.
- Never invent protocol commands, part numbers, limits or log text. Use a clearly marked placeholder.
- While developing, run only against simulated devices. Run against real hardware only when the user asks for it in that session.

## Code approach

- Python. Reuse the existing independent scripts by wrapping them. Do not rewrite a working script without a reason.
- Before writing a driver, look for an existing script in the project that already does the job.
- Keep all limits, ports, addresses and lookup tables in settings files, not in code.
- Use free and open-source libraries only.
- Keep code simple, with short functions and plain names.
- Every test case in the spec has an automated test using simulated devices, including its failure and timeout paths.
