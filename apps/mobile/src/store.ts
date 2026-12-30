import Storage from 'expo-sqlite/kv-store';
const name = (demo:boolean) => demo?'polywitness-samples-v1':'polywitness-library-v1';
export const read = (demo:boolean) => Storage.getItem(name(demo));
export const write = (text: string,demo:boolean) => Storage.setItem(name(demo), text);
