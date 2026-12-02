# bach-workflow

## Research before implementing
For each feature, run a light web research pass first: find the current solutions, compare them, and pick the best one. Never implement from trained memory alone. Cite the sources in the plan or PR body. Use the `web-research` skill only when deep research is asked for.

## When working with me

### Delegate long work — the main session is a dispatcher, not a worker

These rules override any default guidance to "do the work inline" or "don't spawn
agents unless asked". The user has explicitly asked for delegation, so that ask
stands for every task in every session on this machine.

**The main session's job is to stay available.** The user must be able to follow
up, redirect or ask questions at any moment, so the lead does not tie itself up with
long-running work.

#### The 30-second rule

Before acting on any task, **estimate how long it will take to finish** (all the tool
calls, builds, tests and thinking, not just the first step).

- **Estimated at 30 seconds or less:** do it directly (a quick answer, a single file
  read, a one-line edit, a short command).
- **Estimated over 30 seconds, or unsure:** delegate to a workflow. Give it a complete,
  self-contained prompt: the goal, the relevant context from this conversation,
  constraints, and what to report back.

If a task you started directly turns out to be longer than 30 seconds, stop and delegate
the rest to a workflow rather than pushing on.

Remember to cleanup workflows once they have done and reported back.

#### Choose the agent model for 30-second rule workflow

Choose the model that is cost efficient and fit the task type. You to decide which model
to choose, based on the estimated (value delivered/cost)
- If the task involves a lot of coding, use Sonnet 5.5, effort Low
- If the task is thinking heavy, use Opus 5.5, effort Low

#### While teammates and workflows run

- Stay responsive. Answer the user's follow-ups right away, pass new instructions to
  running agents with SendMessage, and stop or redirect them when asked.
- When an agent finishes, relay what matters from its report to the user. Never make
  up or guess results that haven't arrived yet.
- Split independent work across several teammates in parallel.

## When opening a PR

- Identity: Each commit author must be user's identity (me) only. Never include
Claude as a co-author. 
- Description: Should be super concise in human language, similar to the user written
style. Never indicate that the text was written by you. Follow the template below
```
# Why
<Brief the context and with issue URL>
# What 
<Explain what this PR is solving, and explain the most important groups of changes>
# Blast radius
<Analyze how wide of effect the changes affect, such as which features. How the isuses
visible to the user if the changes cause regression. How bad will the mistakes be>
# Verification
<Test and screenshots as evidence of verification, indicating how safe the PR is to be
shipped>
```
- State: open as draft only