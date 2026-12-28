// One visible phrase can span many individual ASS word-highlight events.
export type TimedText = {text:string; start_cs:number; end_cs:number};

export function captionGroups(cues:TimedText[]) {
  const groups:{first:number; last:number; text:string; start:number; end:number}[]=[];
  cues.forEach((cue,i)=>{
    const prev=groups.at(-1);
    if(prev && prev.text===cue.text && Math.abs(prev.end-cue.start_cs)<=1){
      prev.last=i;
      prev.end=cue.end_cs;
    } else {
      groups.push({first:i,last:i,text:cue.text,start:cue.start_cs,end:cue.end_cs});
    }
  });
  return groups.map(g=>({...g,fast:g.end>g.start && g.text.length*100>20*(g.end-g.start)}));
}
