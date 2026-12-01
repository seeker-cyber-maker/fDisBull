#!/usr/bin/env python3
from copy import deepcopy
from hashlib import sha256
import json
import unittest
from actor_palette_composition import compose_actor_palette,SceneInputError

class PaletteTests(unittest.TestCase):
    def test_checkpoint_digest_and_tamper(self):
        values=[0]*512;values[257]=65535
        catalog=json.dumps({'actor_context':{'actor_count':2,'palette':[0]*512}}).encode()
        digest=sha256((2).to_bytes(4,'little')+b''.join(x.to_bytes(2,'little') for x in values)).hexdigest()
        state={'catalog_sha256':sha256(catalog).hexdigest(),'epoch':1,'control_generation':2,'retired':3,
               'pc':4,'view_id':1,'actor_palette_sha256':digest}
        palette={'schema':'fdisbull-scumm-full-actor-palette-1','actor_count':2,'values':values,
                 **state}
        self.assertEqual(compose_actor_palette(catalog_bytes=catalog,state=state,palette=palette)['values'][257],65535)
        for kind in ('value','epoch','bool'):
            bad=deepcopy(palette)
            if kind=='value':bad['values'][257]=1
            elif kind=='epoch':bad['epoch']=2
            else:bad['values'][257]=True
            with self.subTest(kind=kind),self.assertRaises(SceneInputError):
                compose_actor_palette(catalog_bytes=catalog,state=state,palette=bad)
if __name__=='__main__':unittest.main()
