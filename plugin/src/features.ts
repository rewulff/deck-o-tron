/** Signing in with a phone hands a one-time code to the Claude Code CLI. Whether a published plugin may do that is not settled with
 *  Anthropic, so it is switched off in the published ZIP; the sign-in on the Deck itself never passes through us. */
export const PHONE_SIGN_IN = false;

/** Claude Code, with its installation and sign-in, as a brain to choose. Off in the published ZIP for the same reason: there Claude is reached with an API key,
 *  which is what Anthropic asks of programs for others. */
export const CLAUDE_CODE = false;
