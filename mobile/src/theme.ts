export const colors = {
  background: "#F5F7FB",
  surface: "#FFFFFF",
  border: "#D9DEE8",
  text: "#111827",
  textMuted: "#5B6475",
  primary: "#1D4ED8",
  primaryPressed: "#1E40AF",
  onPrimary: "#FFFFFF",
  danger: "#B91C1C",
  dangerSurface: "#FEF2F2",
  successSurface: "#ECFDF5",
  success: "#047857",
  warningSurface: "#FFFBEB",
  warning: "#B45309",
} as const;

export const spacing = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32 } as const;

export const radius = { sm: 6, md: 10, lg: 14 } as const;

export const typography = {
  title: { fontSize: 26, fontWeight: "700" as const, color: colors.text },
  subtitle: { fontSize: 15, color: colors.textMuted },
  label: { fontSize: 14, fontWeight: "600" as const, color: colors.text },
  body: { fontSize: 15, color: colors.text },
  small: { fontSize: 13, color: colors.textMuted },
};
