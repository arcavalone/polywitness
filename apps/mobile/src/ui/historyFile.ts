// The browser supplies bytes from a file chosen by the user. No path or URL
// goes to the local service. The caller owns cancellation and selection state.
export function pickHistory(select:(file:File)=>void){
  const input=document.createElement('input');
  input.type='file';
  input.accept='.json,application/json';
  input.multiple=false;
  input.onchange=()=>{
    const file=input.files?.[0];
    if(file)select(file);
  };
  input.click();
}

export async function readHistoryFile(file:File){
  if(file.size>500000||!file.name.toLowerCase().endsWith('.json'))
    throw Error('Select a history JSON file up to 500 KB.');
  return new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
}
