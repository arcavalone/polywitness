// Browser preview has its own local storage. Never import the native database here.
const name = (demo:boolean) => demo?'polywitness-samples-v1':'polywitness-library-v1';
export async function read(demo:boolean) { return localStorage.getItem(name(demo)); }
export async function write(text: string,demo:boolean) { localStorage.setItem(name(demo), text); }
