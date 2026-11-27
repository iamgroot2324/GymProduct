/**
 * Client-side validation mirroring the backend rules (backend/app/schemas), so users get
 * instant feedback. The server remains the authority and re-validates everything.
 * Each validator returns an error message, or null when the value is valid.
 */

export const PASSWORD_MIN_LENGTH = 10;
export const PASSWORD_MAX_LENGTH = 128;

// Pragmatic shape check; the server performs full RFC-compliant validation.
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function validateEmail(value: string): string | null {
  const email = value.trim();
  if (!email) return "Email is required.";
  if (email.length > 254 || !EMAIL_PATTERN.test(email)) return "Enter a valid email address.";
  return null;
}

export function validatePassword(value: string): string | null {
  if (value.length < PASSWORD_MIN_LENGTH) {
    return `Password must be at least ${PASSWORD_MIN_LENGTH} characters.`;
  }
  if (value.length > PASSWORD_MAX_LENGTH) {
    return `Password must be at most ${PASSWORD_MAX_LENGTH} characters.`;
  }
  if (!/\p{L}/u.test(value) || !/\p{Nd}/u.test(value)) {
    return "Password must contain at least one letter and one number.";
  }
  return null;
}

export function validateName(value: string, label = "Name", min = 1, max = 120): string | null {
  const name = value.trim();
  if (name.length < min) return min > 1 ? `${label} must be at least ${min} characters.` : `${label} is required.`;
  if (name.length > max) return `${label} must be at most ${max} characters.`;
  return null;
}

export function validateCurrency(value: string): string | null {
  return /^[A-Za-z]{3}$/.test(value.trim()) ? null : "Use a 3-letter ISO currency code, e.g. NPR or USD.";
}
