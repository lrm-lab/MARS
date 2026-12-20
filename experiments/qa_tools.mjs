// The model never chooses an App, batch, space, principal, key or revision.
import {createConnection} from 'node:net';

const text = {type:'string',minLength:1};
const schema = fields => ({
  type:'object', additionalProperties:false,
  properties:Object.fromEntries(fields.map(field=>[field,text])), required:fields,
});

export default function register(pi) {
  const operation=process.env.MARS_QA_TOOL;
  const tools=operation==='read'
    ? [['mars_search','Search the assigned MARS group. Use a short query.', ['q']],
       ['mars_read','Read the current original by exact shared ID from search.', ['id']]]
    : [['mars_publish','Publish the requested synthetic fact exactly once. Preserve stated time and scope. Never invent a schedule or additional conditions.',
        {create:['title','body'],correct:['title','body','reason'],withdraw:['reason']}[operation]]];
  for(const [name,description,fields] of tools) {
    pi.registerTool({name,label:name,description,parameters:schema(fields),
      async execute(call,args) {
        const response=await new Promise((resolve,reject)=>{
          const stream=createConnection({path:process.env.MARS_QA_SOCKET});
          let raw='';
          stream.setEncoding('utf8');
          stream.setTimeout(40000,()=>stream.destroy(new Error('dispatch timeout')));
          stream.on('connect',()=>stream.write(JSON.stringify({call,name,args})+'\n'));
          stream.on('data',chunk=>{raw+=chunk;});
          stream.on('error',reject);
          stream.on('end',()=>resolve(raw));
        });
        const reply=JSON.parse(response);
        return {content:[{type:'text',text:JSON.stringify(reply.result ?? {status:reply.status})}],
                details:{},isError:reply.status!==200};
      }});
  }
}
