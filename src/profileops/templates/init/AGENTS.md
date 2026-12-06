# AGENTS.md — profileops data workspace

This is a researcher's **private** profile registry. Agents may propose changes and run
read-only commands. Follow these rules:

1. Never copy registry, inbox or journal content to public places (issues, PRs of public
   repositories, chat logs, websites). Only `profileops build` output under `build/site`
   is public, and only after `profileops check-leaks` passes.
2. Do not edit `registry/` to publish something (visibility `private` → `public`) or to
   delete records without the researcher's explicit approval in this conversation.
3. Submit new information as candidates, not as direct edits:
   `profileops submit candidates.json` (see the profileops `agents/` contract). They go
   through the same matching, policy and inbox as any other source.
4. Resolve inbox items only when asked: `profileops inbox show <id>`, then
   `profileops inbox approve|reject <id>`. Report what you decided and why.
5. Use `--dry-run` first for every import, and show the summary.

Useful read-only commands: `profileops status`, `profileops validate`,
`profileops inbox list`, `profileops show <record-id>`.
