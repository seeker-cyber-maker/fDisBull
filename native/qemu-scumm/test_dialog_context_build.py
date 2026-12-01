from pathlib import Path
from dialog_composition import dialog_snapshot_bytes
import subprocess
import tempfile

def test_dialog_context():
    base=Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='scumm-dialog-') as tmp:
        binary=Path(tmp)/'test'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',str(base/'test_dialog_context.c'),str(base/'overlay/target/scumm/dialog_context.c'),'-o',str(binary)],check=True)
        run=subprocess.run([str(binary)],check=True,capture_output=True,text=True)
        profile={'version':2,'dialect':0,'maniac':0,'demo':0,'old256':0,'color16':0,'platform_profile':1,'plain_ltr':1,'plain_conversion':1,'enhancements_disabled':1,'translation_disabled':1,'screen_width':32,'screen_top':0,'screen_id':2,'strip_count':4,'screen_topline':0,'screen_height':40,'catalog_sha256':'a'*64}
        message={'generation':0,'have_msg':0,'talk_delay':0,'msg_count':0,'buffer_pos':0,'v1_talking_actor':255,'renderer_start_left':0,'renderer_charset_id':0,'keep_text':False,'have_actor_speech_msg':False,'charset_color':0,'renderer_color':0,'string_slot_color':0,'default_text_speed':0,'charset_disable_offsets_x':False,'renderer_center':False,'force_2byte_height':False}
        ui={'generation':0,'has_mask':False,'post_gui_mask':False,'first_char':False,'focus_active':True,'text_screen':0,'left':0,'top':0,'right':31,'next_left':0,'next_top':0,'text_rect':[0,0,0,0],'focus':[0,0,0,0]}
        d={'profile':profile,'message':message,'ui':ui,'dialog_epoch':12,'top':[40]*4,'bottom':[0]*4}
        lines=run.stdout.splitlines();assert len(lines)==2 and lines[0]==dialog_snapshot_bytes(d).hex()
        d['message']['have_msg']=1;d['message']['generation']=5;d['ui']['has_mask']=True;d['ui']['generation']=3;d['top'][0]=0;d['bottom'][0]=8
        assert lines[1]==dialog_snapshot_bytes(d).hex()
if __name__=='__main__':test_dialog_context()
