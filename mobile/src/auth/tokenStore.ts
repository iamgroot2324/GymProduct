import * as SecureStore from "expo-secure-store";

/**
 * Token storage.
 * - The short-lived access token is kept in memory only.
 * - The refresh token is kept in the OS keystore (iOS Keychain / Android Keystore-backed
 *   storage) via expo-secure-store, never in AsyncStorage or plain files.
 */
const REFRESH_TOKEN_KEY = "gymnexus.refreshToken";

const SECURE_OPTIONS: SecureStore.SecureStoreOptions = {
  // iOS: readable after first unlock (so background refresh works) and never migrated
  // to another device through backups.
  keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY,
};

let accessToken: string | null = null;

export const tokenStore = {
  getAccessToken(): string | null {
    return accessToken;
  },
  setAccessToken(token: string | null): void {
    accessToken = token;
  },
  getRefreshToken(): Promise<string | null> {
    return SecureStore.getItemAsync(REFRESH_TOKEN_KEY, SECURE_OPTIONS);
  },
  setRefreshToken(token: string): Promise<void> {
    return SecureStore.setItemAsync(REFRESH_TOKEN_KEY, token, SECURE_OPTIONS);
  },
  clearRefreshToken(): Promise<void> {
    return SecureStore.deleteItemAsync(REFRESH_TOKEN_KEY, SECURE_OPTIONS);
  },
};
