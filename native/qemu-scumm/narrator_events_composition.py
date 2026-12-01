"""Strict domain validation for staged narrator SCENE changes.

Call only with already checkpoint/digest-validated dialog and speech packets;
this is a typed-change validator, not history reconstruction or authentication.
"""
from events3_composition import SceneInputError,integer

def need(ok):
    if not ok:raise SceneInputError('invalid narrator change')

def validate_narrator_change(change,bank,dialog,speech):
    need(all(type(x) is dict for x in (change,bank,dialog,speech)) and bank.get('full') is True and type(bank.get('version')) is int and bank['version'] in (0,1,2) and bank.get('dialect')=='classic')
    profile=dialog.get('profile');need(type(profile) is dict and profile.get('catalog_sha256')==bank.get('catalog_sha256')==speech.get('catalog_sha256') and type(profile.get('version')) is int and profile['version']==bank['version'])
    domain=change.get('domain');field=change.get('field');subject=change.get('subject');kind=change.get('value_kind')
    need(type(field) is int and type(subject) is int and type(kind) is int and change.get('source_id')==0 and type(change.get('source_id')) is int and change.get('source_sha256')==bank['catalog_sha256'])
    lo=0;hi=(1<<64)-1;sign=False
    if domain=='text' and field==9:
        need(subject==0);hi=255
    elif domain=='dialog':
        need(1<=field<=16 and (subject==0 if field!=15 else True))
        if field in (1,3,7,8,16):hi=255
        elif field==2:lo,hi,sign=-32768,32767,True
        elif field==4:lo,hi,sign=0,512,True
        elif field in (5,6,10,11,12):hi=1
        elif field in (9,13):lo,hi,sign=-(1<<31),(1<<31)-1,True
        elif field==15:
            ci=10 if bank['version']==0 else 7;allowed={3,ci}
            if not (profile.get('maniac')==1 and bank['version']<=1):allowed.add(41)
            need(subject in allowed and integer(bank.get('variable_count'),1,65536) and subject<bank['variable_count']);lo,hi,sign=-(1<<31),(1<<31)-1,True
    elif domain=='text_ui':
        need(1<=field<=16)
        if field in (14,15):need(integer(subject,0,profile['strip_count']-1));lo,hi,sign=0,profile['screen_height'],True
        else:
            need(subject==0)
            if field in (1,2,3,4,5):lo,hi,sign=-(1<<31),(1<<31)-1,True
            elif field in (9,10,11,12):lo,hi,sign=-32768,32767,True
            elif field in (6,7,13):hi=1
            elif field==8:hi=65535
            else:need(field==16)
    elif domain=='audio_talk':
        need(subject==0 and field in (1,2,3))
        if field==1:hi=255
        elif field==2:hi=2
    else:raise SceneInputError('unsupported narrator domain')
    need(kind==int(sign) and all(integer(change.get(k),lo,hi) for k in ('before','after')) and change['before']!=change['after'])
    if (domain,field) in (('dialog',14),('audio_talk',3)):need(change['after']==change['before']+1)
    if (domain,field)==('text_ui',16):need(change['after']>change['before'])
    return True
