"""Computer use: ARIA planning steps on MORICE's PC, one validated step at a time.

`actions`   what a step can be. Anything else is not a step.
`policy`    whether a step may run, needs his yes, or never runs.
`planner`   asks a model for the next step, given what is on screen.
`service`   the task's life: states, pairing, approval, verification.

The hands are a separate program, `apps/desktop`. It connects to this API; the
API cannot connect to it, and it checks every step against its own rules again.
"""
