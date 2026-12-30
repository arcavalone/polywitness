import React, { createContext, useContext, useState } from 'react';
import {
  Platform, Pressable, StyleSheet, Text, TextInput, View,
  type PressableProps, type TextInputProps, type TextProps, type ViewStyle,
} from 'react-native';

export const light = {
  bg: '#eff3f9', panel: '#ffffff', raised: '#f5f8fd', line: '#d6e0eb',
  text: '#102034', muted: '#486076', blue: '#194fb7', green: '#00684f',
  red: '#a82a40', chosen: '#e6f0ff', button: '#194fb7', white: '#ffffff',
};
export const dark: typeof light = {
  bg: '#080e17', panel: '#111b29', raised: '#162436', line: '#29394e',
  text: '#eef5ff', muted: '#abbdd2', blue: '#8ebaff', green: '#5ce0bb',
  red: '#ff9aa8', chosen: '#1d3659', button: '#2b66d9', white: '#ffffff',
};
export const Palette = createContext(light);
export const useColors = () => useContext(Palette);

export const s = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  split: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 },
  grow: { flex: 1, minWidth: 0 },
  page: { gap: 20, padding: 16, paddingBottom: 32, width: '100%', maxWidth: 680, alignSelf: 'center' },
  heading: { fontSize: 26, fontWeight: '700', letterSpacing: -0.7 },
  title: { fontSize: 19, fontWeight: '700', letterSpacing: -0.3 },
  strong: { fontWeight: '600' },
  right: { textAlign: 'right' },
  list: { gap: 8 },
  item: { paddingVertical: 13, gap: 5 },
  action: { minHeight: 48, minWidth: 44, borderRadius: 9, alignItems: 'center', justifyContent: 'center' },
});

export function T({ small, tone = small ? 'muted' : 'text', style, ...rest }:
  TextProps & { small?: boolean; tone?: keyof typeof light }) {
  const c = useColors();
  return <Text {...rest} style={[{ color: c[tone], fontSize: small ? 13 : 16,
    fontVariant: ['tabular-nums'], flexShrink: 1 }, style]} />;
}

export function Panel({ children }: React.PropsWithChildren) {
  const c = useColors();
  return <View style={{ backgroundColor: c.panel, borderRadius: 16, padding: 16, gap: 12 }}>{children}</View>;
}

export function Rule() {
  return <View style={{ height: StyleSheet.hairlineWidth, backgroundColor: useColors().line }} />;
}

export function Tap({ primary, style, disabled, ...rest }: Omit<PressableProps, 'style'> &
  { primary?: boolean; style?: ViewStyle }) {
  const c = useColors();
  const [focus, setFocus] = useState(false);
  // React Native Web reads ARIA properties directly. Preserve the native
  // state as well so both renderers announce the same selection.
  const state=rest.accessibilityState;
  const web=Platform.OS==='web'&&state?{
    'aria-expanded':state.expanded,
    ...(rest.accessibilityRole==='tab'?{'aria-selected':state.selected}:{'aria-pressed':state.selected}),
  }:{};
  return <Pressable accessibilityRole="button" {...web} {...rest} disabled={disabled}
    onFocus={() => setFocus(true)} onBlur={() => setFocus(false)}
    style={({ pressed }) => [s.action, primary && { backgroundColor: c.button, paddingHorizontal: 14 },
      style, focus && {outlineColor:c.green,outlineWidth:2,outlineOffset:1},
      { opacity: disabled ? 0.55 : pressed ? 0.7 : 1 }]} />;
}

export function Field({style,...props}: TextInputProps) {
  const c = useColors();
  const [focus, setFocus] = useState(false);
  return <TextInput autoCapitalize="none" autoCorrect={false} spellCheck={false}
    placeholderTextColor={c.muted} selectionColor={c.blue}
    onFocus={() => setFocus(true)} onBlur={() => setFocus(false)}
    style={[{ backgroundColor: c.raised, color: c.text, fontSize: 16, borderRadius: 9, minHeight: 50,
      paddingHorizontal: 12, borderColor:c.muted,borderWidth:1},focus && {outlineColor:c.green,outlineWidth:2,outlineOffset:1},style]}
    {...props} />;
}

export function Choices<K extends string>({ options, value, change }: {
  options: [K, string][]; value: K; change: (key: K) => void;
}) {
  const c = useColors();
  return <View style={{ backgroundColor: c.raised, flexDirection: 'row', borderRadius: 10, flexWrap: 'wrap' }}>
    {options.map(([key, label]) => <Tap key={key} accessibilityState={{ selected: value === key }}
      onPress={() => change(key)} style={{ flexGrow: 1, paddingHorizontal: 7,
        backgroundColor: value === key ? c.chosen : c.raised }}>
      <T small tone={value === key ? 'blue' : 'muted'} style={s.strong}>{label}</T>
    </Tap>)}
  </View>;
}
