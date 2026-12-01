import { createContext, useContext } from 'react';

/** Run/session ids for widget-level disagree → steering / next-turn memory. */
export const FeedbackContext = createContext({
  runId: null,
  sessionId: null,
});

export function useFeedbackContext() {
  return useContext(FeedbackContext);
}
