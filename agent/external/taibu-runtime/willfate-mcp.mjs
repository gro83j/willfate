// Keep the existing stdio process/protocol. Local overrides survive npm install.
import {getToolContract} from 'taibu-core/mcp';
import {tools,toolByName} from './node_modules/taibu-core/dist/mcp/tools.js';
import {calculateAstrologyExtended,calculateAdvanced,houseOf} from './astrology-extension.mjs';

const astrology=getToolContract('astrology');
astrology.execute=calculateAstrologyExtended;
const render=astrology.renderJSON;
astrology.renderJSON=(result,options)=>{
  const json=render(result,options);
  for(const row of json.当前流运触发||[]) {
    const factor=result.transit.bodies.find(p=>p.label===row.流运星体);
    if(factor) row.本命落宫=houseOf(factor.position.decimal,result.natal.houses);
  }
  return json;
};
const advanced={
  definition:{name:'astrology_advanced',description:'按需计算次限行星和本年太阳返照；不调用模型。',
    inputSchema:{type:'object',properties:{...astrology.definition.inputSchema.properties,
      targetDate:{type:'string'},methods:{type:'array',items:{type:'string',enum:['secondary_progression','solar_return']}},
      returnLatitude:{type:'number'},returnLongitude:{type:'number'}},
      required:['birthYear','birthMonth','birthDay','birthHour','latitude','longitude','targetDate','methods']},
    annotations:{readOnlyHint:true,destructiveHint:false,idempotentHint:true,openWorldHint:false}},
  execute:calculateAdvanced,renderJSON:result=>result,renderText:result=>JSON.stringify(result),
  outputSchema:{type:'object',additionalProperties:true},
};
tools.push(advanced);toolByName.set('astrology_advanced',advanced);
await import('./node_modules/taibu-mcp/dist/index.js');
