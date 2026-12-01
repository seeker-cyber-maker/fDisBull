from copy import deepcopy
import pytest
from events3_composition import SceneInputError
from narrator_events_composition import validate_narrator_change

def test_domain_ranges_subjects_and_provenance():
    h='a'*64;bank={'full':True,'version':2,'dialect':'classic','catalog_sha256':h,'variable_count':128};dialog={'profile':{'catalog_sha256':h,'version':2,'maniac':0,'strip_count':4,'screen_height':40}};speech={'catalog_sha256':h}
    def c(domain,field,subject,before,after,kind):return {'domain':domain,'field':field,'subject':subject,'before':before,'after':after,'value_kind':kind,'source_id':0,'source_sha256':h}
    for row in (c('text',9,0,3,14,0),c('dialog',15,7,0,1,1),c('dialog',2,0,0,72,1),c('text_ui',14,2,40,0,1),c('audio_talk',3,0,5,6,0)):
        assert validate_narrator_change(row,bank,dialog,speech)
    for row in (c('dialog',15,8,0,1,1),c('text_ui',14,4,40,0,1),c('text_ui',9,0,0,32768,1),c('audio_talk',3,0,5,7,0),c('text',9,0,3,256,0)):
        with pytest.raises(SceneInputError):validate_narrator_change(row,bank,dialog,speech)
    bad=c('dialog',1,0,0,1,0);bad['source_id']=False
    with pytest.raises(SceneInputError):validate_narrator_change(bad,bank,dialog,speech)
    bad=c('dialog',15,41,0,255,1);private=deepcopy(dialog);private['profile']['maniac']=1;v1=deepcopy(bank);v1['version']=1;private['profile']['version']=1
    with pytest.raises(SceneInputError):validate_narrator_change(bad,v1,private,speech)
