import { describeError, isApiError } from "@gymnexus/api-client";

export type FieldErrors = Record<string, string>;

export interface FormFeedback {
  fieldErrors: FieldErrors;
  formError: string | null;
}

/**
 * Splits an error from the API into messages shown next to `fields` and a form-level
 * message for everything else (bad credentials, rate limiting, network failures, ...).
 */
export function feedbackFromError(error: unknown, fields: readonly string[]): FormFeedback {
  if (!isApiError(error)) return { fieldErrors: {}, formError: describeError(error) };

  const fieldErrors: FieldErrors = {};
  const otherMessages: string[] = [];
  for (const [field, message] of Object.entries(error.fieldErrors())) {
    if (fields.includes(field)) fieldErrors[field] = message;
    else otherMessages.push(message);
  }
  for (const detail of error.details) {
    if (!detail.field) otherMessages.push(detail.message);
  }

  const hasFieldErrors = Object.keys(fieldErrors).length > 0;
  const formError =
    otherMessages.length > 0 ? otherMessages.join("\n") : hasFieldErrors ? null : error.message;
  return { fieldErrors, formError };
}
