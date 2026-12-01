#!/usr/bin/env python3
"""Provisional authored narrator oracle; no guest until QOM contract/review.

`scumm-full-dialog-json` and `scumm-full-audio-talk-json` are proposed names,
not evidence of existing native getters. The sole guest owner runs this later.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from audio_composition import compose_audio
from audio_talk_composition import compose_audio_talk,audio_talk_snapshot_bytes
from dialog_composition import compose_dialog
from events3_composition import load_full_view,compose_events3,SceneInputError
from resource_context_composition import bind_resource_context
from scene_composition import read_candidates
from test_audio_native import build as audio_build
from test_native import QMP,expect,sha256_file,CheckFailure
from text_context_composition import compose_text

def make(base,version,case):
    path,_=audio_build(base,version,'zero_query');cat=json.loads(path.read_bytes());demo=case=='demo';maniac=version==0 or demo
    prefix=bytes.fromhex('1a03091a0a08') if version==0 else bytes.fromhex('1a0309001a070800');payload=b'' if case=='empty' else b'Q'*48 if case in ('long','long_loss') else b'Hi';code=prefix+bytes.fromhex('14ff')+payload+b'\x00\x00';cat['code_sha256']=sha256(code).hexdigest();cat['code_size']=len(code);cat['resource_context']['game']='maniac' if maniac else 'other'
    width=512 if case in ('long','long_loss') else 32;strips=width//8
    cat['text_context']={'plain_conversion_profile':True,'enhancements_disabled':True,'translation_disabled':True,'screen_width':width,'charset_initial':'zero','actor_to_print':0,'xpos':7,'ypos':8,'right':30,'center':True,'overhead':True}
    message={'generation':0,'have_msg':0,'talk_delay':0,'msg_count':0,'buffer_pos':0,'v1_talking_actor':255,'renderer_start_left':0,'renderer_charset_id':0,'keep_text':False,'have_actor_speech_msg':False,'charset_color':0,'renderer_color':0,'string_slot_color':3,'default_text_speed':6,'charset_disable_offsets_x':False,'renderer_center':False,'force_2byte_height':False}
    ui={'generation':0,'has_mask':False,'post_gui_mask':False,'first_char':False,'focus_active':True,'text_screen':0,'left':0,'top':0,'right':width-1,'next_left':4,'next_top':5,'text_rect':[0,0,0,0],'focus':[0,0,0,0]}
    cat['dialog_context']={'schema_version':1,'maniac':int(maniac),'demo':int(demo),'old256':0,'color16':0,'platform_profile':1,'plain_ltr':1,'plain_conversion':1,'enhancements_disabled':1,'translation_disabled':1,'screen_width':width,'screen_top':0,'screen_id':2,'strip_count':strips,'screen_topline':0,'screen_height':40,'initial_message':message,'initial_ui':ui,'initial_top':[40]*strips,'initial_bottom':[0]*strips}
    path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,len(prefix)

def capture(q,path,code):
    raw=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,raw,state)
    bank,_=bind_resource_context(catalog_bytes=raw,state=state,wrapper=json.loads(q.get('scumm-full-resource-context-json')),bank=bank)
    audio=compose_audio(catalog_bytes=raw,state=state,audio=json.loads(q.get('scumm-full-audio-json')),bank=bank)['audio']
    text=compose_text(catalog_bytes=raw,state=state,text=json.loads(q.get('scumm-full-text-json')),bank=bank)['text']
    dialog_raw=json.loads(q.get('scumm-full-dialog-json'));speech_raw=json.loads(q.get('scumm-full-audio-talk-json'))
    dialog=compose_dialog(catalog_bytes=raw,state=state,dialog=dialog_raw)['dialog'];speech=compose_audio_talk(catalog_bytes=raw,state=state,speech=speech_raw)['speech']
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state,catalog_bytes=raw,dialog=dialog_raw,speech=speech_raw)
    return state,bank,audio,text,dialog,speech,journal

def logical(audio,text,dialog,speech):
    return {'audio':{k:deepcopy(audio[k]) for k in ('queue_pos','queue','last_sound','cd_sound','music_timer','replacement_start','external_uncertain')},'text':{k:deepcopy(text[k]) for k in ('actor_to_print','xpos','ypos','right','center','overhead','has_source','charset_sha256','source','instruction_pc','text_start','text_size','source_slot','source_slot_generation')},'message':{k:v for k,v in dialog['message'].items() if k!='generation'},'ui':{k:deepcopy(v) for k,v in dialog['ui'].items() if k!='generation'},'top':deepcopy(dialog['top']),'bottom':deepcopy(dialog['bottom']),'speech':{k:speech[k] for k in ('digi_mode','handle_state')}}

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);results=[];long_expected=None
    for version,case in ((0,'plain'),(1,'plain'),(2,'plain'),(1,'demo'),(2,'demo'),(2,'empty'),(2,'long'),(2,'long_loss')):
     baseline=None
     for mask in ([3] if case=='long_loss' else range(4)):
      with tempfile.TemporaryDirectory(prefix='scumm-narrator-native-') as tmp:
       path,code,print_pc=make(Path(tmp),version,case)
       with QMP(a.qemu,version,code,30,full_catalog=path) as q:
        q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',2 if case=='long_loss' else 4096)
        before,bank,a0,t0,d0,s0,_=capture(q,path,code);initial_speech=deepcopy(s0);initial_dialog=deepcopy(d0);graph=read_candidates(q,bank);expect(before['retired'],0,'static graph before execution');assert any(n['source']['pc']==print_pc and 'text' in n['instruction']['effect_domains'] for n in graph['nodes'])
        q.run();state,bank,a1,t1,d1,s1,journal=capture(q,path,code);count=0 if case=='empty' else 48 if case in ('long','long_loss') else 2;color=14 if version==0 else 1 if case=='demo' and version==1 else 15 if case=='demo' else 3
        expect((state['status'],state['fault'],state['pc'],state['retired']),(3,0,len(code),4),'narrator terminal');expect((state['vars'][3],state['vars'][10 if version==0 else 7]),(255,count),'message globals')
        expect((d1['message']['have_msg'],d1['message']['talk_delay'],d1['message']['msg_count'],d1['message']['buffer_pos'],d1['message']['keep_text'],d1['message']['have_actor_speech_msg'],d1['message']['string_slot_color']),(1,60+6*count,0,count+1,False,True,color),'logical message state')
        expect((d1['ui']['focus_active'],d1['ui']['has_mask'],d1['ui']['next_left'],d1['ui']['next_top']),(False,bool(count),count*8,0),'logical focus/mask/cursor')
        if count:expect((d1['ui']['text_rect'],d1['top'],d1['bottom']),([0,0,count*8,8],[0]*(count+1)+[40]*(len(d1['top'])-count-1),[8]*(count+1)+[0]*(len(d1['bottom'])-count-1)),'glyph rectangle and virtual-screen dirty ranges')
        expect((t1['actor_to_print'],t1['charset_sha256'],t1['instruction_pc'],t1['text_start'],t1['text_size']),(255,sha256((b'' if not count else b'Q'*48 if count==48 else b'Hi')+bytes(512-count)).hexdigest(),print_pc,print_pc+2,count+1),'prepared private text')
        expect((s1['digi_mode'],s1['handle_state']),(0,1),'native speech remains idle')
        obs=journal['observation'];rows=journal['witnesses'];disasm=[x for x in rows if x['channel']==0]
        if case=='long_loss':expect(sum(obs['dropped'])>0,True,'bounded journal reports actual loss')
        else:expect((obs['dropped'],obs['exhausted']),([0,0],False),'no observer loss');expect(len(disasm),4 if mask&1 else 0,'retirement capture')
        if mask&1 and case!='long_loss':
         witness=next(r for r in disasm if r['pc']==print_pc);ci=10 if version==0 else 7
         writes=([{'index':41,'before':0,'after':255}] if not (version==0 or case=='demo' and version==1) else [])+[{'index':3,'before':9,'after':255},{'index':ci,'before':8,'after':0}]+[{'index':ci,'before':i,'after':i+1} for i in range(count)]
         expect(witness['implicit_writes'],writes,'ordered direct variable history')
        changes=[r['change'] for r in rows if r['channel']==1 and r['pc']==print_pc]
        if mask&2 and case!='long_loss':
         text_fields=[c['field'] for c in changes if c['domain']=='text'];expect(text_fields,[1,2,3,4,5,6]+([9] if color!=3 else [])+[7,8],'source-ordered text and slot-color changes')
         have=[(c['before'],c['after']) for c in changes if c['domain']=='dialog' and c['field']==1];expect(have,[(0,255),(255,1)],'local message state, distinct from variable')
         actual_writes=[(c['subject'],c['before'],c['after']) for c in changes if c['domain']=='dialog' and c['field']==15]
         expected_writes=([(41,0,255)] if not (version==0 or case=='demo' and version==1) else [])+[(3,9,255),(10 if version==0 else 7,8,0)]+[(10 if version==0 else 7,i,i+1) for i in range(count)]
         expect(actual_writes,expected_writes,'ordered scene variable changes')
         expect(any(c['domain']=='audio_talk' and c['field']==3 for c in changes),True,'speech generation bound')
         expect(any(c['domain']=='text_ui' and c['field']==7 and c['after']==1 for c in changes),bool(count),'logical mask only when glyphs processed')
        elif not mask&2:expect(changes,[],'scene channel disabled')
        bad=deepcopy(s1);bad['digi_mode']^=1
        try:compose_audio_talk(catalog_bytes=path.read_bytes(),state=state,speech=bad)
        except SceneInputError:pass
        else:raise AssertionError('altered speech accepted')
        try:compose_audio_talk(catalog_bytes=path.read_bytes(),state=state,speech=initial_speech)
        except SceneInputError:pass
        else:raise AssertionError('mixed speech checkpoint accepted')
        forged=deepcopy(s1);forged['audio_talk_epoch']+=1;forged['audio_talk_sha256']=sha256(audio_talk_snapshot_bytes(forged)).hexdigest();fake_state=deepcopy(state);fake_state['audio_talk_epoch']=forged['audio_talk_epoch'];fake_state['audio_talk_sha256']=forged['audio_talk_sha256']
        try:compose_audio_talk(catalog_bytes=path.read_bytes(),state=fake_state,speech=forged)
        except SceneInputError:pass
        else:raise AssertionError('forged speech/audio epoch accepted')
        try:compose_dialog(catalog_bytes=path.read_bytes(),state=state,dialog=initial_dialog)
        except ValueError:pass
        else:raise AssertionError('mixed dialog checkpoint accepted')
        actual=logical(a1,t1,d1,s1)
        if case=='long' and mask==3:long_expected=deepcopy(actual)
        if case=='long_loss':expect(actual,long_expected,'journal loss preserves logical state')
        if baseline is None:baseline=deepcopy(actual)
        else:expect(actual,baseline,'mask independent logical state')
        original=logical(a0,t0,d0,s0)
        for reset in ('software','system'):
         if reset=='software':q.set('scumm-restart',True)
         else:q.reset()
         st,_,aa,tt,dd,ss,_=capture(q,path,code);expect((st['retired'],st['pc']),(0,0),reset+' checkpoint');expect(logical(aa,tt,dd,ss),original,reset+' logical reset')
         q.run();st,_,aa,tt,dd,ss,_=capture(q,path,code);expect((st['status'],st['retired']),(3,4),reset+' replay');expect(logical(aa,tt,dd,ss),actual,reset+' logical replay')
        results.append({'version':version,'dialect':'classic','case':case,'mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'executed','status':state['status'],'fault':state['fault'],'retired':state['retired'],'graph':graph,'witnesses':deepcopy(rows),'history_complete':case!='long_loss','passed':True})
    for mask in range(4):
     with tempfile.TemporaryDirectory(prefix='scumm-dialog-main-screen-') as tmp:
      path,code,print_pc=make(Path(tmp),2,'plain');cat=json.loads(path.read_bytes());cat['dialog_context']['screen_id']=0;path.write_text(json.dumps(cat,sort_keys=True)+'\n')
      with QMP(a.qemu,2,code,30,full_catalog=path) as q:
       q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096);before,_,a0,t0,d0,s0,_=capture(q,path,code);q.run();state,_,a1,t1,d1,s1,journal=capture(q,path,code)
       expect((state['status'],state['fault'],state['pc'],state['retired'],state['blocked_reason']),(6,0,print_pc,2,'text_layout_required'),'main-screen gfx usage dependency')
       expect(logical(a1,t1,d1,s1),logical(a0,t0,d0,s0),'main-screen gate preserves dialog, text, speech and audio')
       expect((journal['observation']['dropped'],journal['observation']['exhausted']),([0,0],False),'main-screen no observer loss');rows=journal['witnesses'];expect(len([r for r in rows if r['channel']==0]),2 if mask&1 else 0,'only scalar prefix retires')
       for reset in ('software','system'):
        if reset=='software':q.set('scumm-restart',True)
        else:q.reset()
        q.run();again,_,aa,tt,dd,ss,_=capture(q,path,code);expect((again['status'],again['fault'],again['pc'],again['retired'],again['blocked_reason']),(6,0,print_pc,2,'text_layout_required'),reset+' gate');expect(logical(aa,tt,dd,ss),logical(a0,t0,d0,s0),reset+' unchanged gated state')
       results.append({'version':2,'dialect':'classic','case':'main_screen','mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'dependency','status':state['status'],'fault':state['fault'],'retired':state['retired'],'witnesses':deepcopy(rows),'passed':True})
    admissions=[]
    for variant in ('prior_mask','invalid_profile','strip_count','odd_width','text_dialog_width','text_camera_width'):
     with tempfile.TemporaryDirectory(prefix='scumm-dialog-admission-') as tmp:
      path,code,_=make(Path(tmp),2,'plain');cat=json.loads(path.read_bytes())
      if variant=='prior_mask':cat['dialog_context']['initial_ui']['has_mask']=True;reason='SCUMM_FULL: invalid dialog initial model'
      elif variant=='invalid_profile':cat['dialog_context']['plain_ltr']=0;reason='SCUMM_FULL: invalid dialog plain_ltr'
      elif variant=='strip_count':cat['dialog_context']['strip_count']=5;cat['dialog_context']['initial_top']=[40]*5;cat['dialog_context']['initial_bottom']=[0]*5;reason='SCUMM_FULL: dialog strip count conflicts with screen width'
      elif variant=='odd_width':cat['dialog_context']['screen_width']=31;reason='SCUMM_FULL: dialog strip count conflicts with screen width'
      elif variant=='text_dialog_width':cat['dialog_context']['screen_width']=24;cat['dialog_context']['strip_count']=3;cat['dialog_context']['initial_top']=[40]*3;cat['dialog_context']['initial_bottom']=[0]*3;reason='SCUMM_FULL: text and dialog screen widths conflict'
      else:
       cat['camera_context']={'current_x':200,'destination_x':200,'screen_start_strip':0,'left_trigger':10,'right_trigger':30,'mode':1,'follow_actor':0,'moving_to_actor':1,'screen_width':320,'room_width':640,'strip_count':40,'room_id':4,'room_generation':2,'room_known':True,'trigger_known':True,'strip_known':True,'strip_count_known':True,'snap_scroll':False};reason='SCUMM_FULL: text and camera screen widths conflict'
      path.write_text(json.dumps(cat,sort_keys=True)+'\n');q=QMP(a.qemu,2,code,30,full_catalog=path)
      try:
       with q:pass
      except CheckFailure as exc:
       if 'deadline' in str(exc) or reason not in str(exc):raise
       expect(q.process.returncode if q.process else None,1,'dialog admission failure')
      else:raise AssertionError('unsupported dialog declaration admitted')
      admissions.append({'case':variant,'version':2,'dialect':'classic','code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'reason':reason,'outcome':'admission_rejected','passed':True})
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump({'schema':'fdisbull-dialog-narrator-native-1','binary_sha256':binary,'cases':results,'admission_rejections':admissions,'qualification':'authored logical model, no pixel or speech playback claim'},f,indent=2);f.write('\n')
if __name__=='__main__':main()
