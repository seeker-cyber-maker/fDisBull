"""Common UIL score package for the cooperative DOS guest."""
from fdisbull.common_uil import FORMAT, PRESENTATION, ORCHESTRATION, digest
from fdisbull.uil_store import PACKAGE


def score_package(lines=('Score ', 'updated')):
    body = [dict(op='set', dst=0, value=dict(op='mul', type='u16', args=[dict(var=0), dict(var=1)]))]
    body.extend(dict(op='effect', service='text.show', inputs=[dict(const=n)]) for n in range(len(lines)))
    function = dict(variables=[dict(type='u16'), dict(type='u16')], inputs=[0, 1], outputs=[0],
                    constants=[dict(type='resource') for _ in lines], max_steps=128, body=body)
    program = dict(format=FORMAT, capabilities=['core.scalar@1'] + (['host.effects@1'] if lines else []),
                   imports=[], functions=[function], entry=0)
    bindings = dict(initial=['0', '0'], constants=list(range(len(lines))))
    presentation = dict(format=PRESENTATION, program_sha256=digest(program), functions=[bindings],
                        resources=[dict(kind='text', text=text) for text in lines])
    return dict(format=PACKAGE, program=program, presentation=presentation,
                catalog=dict(format='fdisbull-uil-catalog-1', groups=[], rejected=[]),
                orchestration=dict(format=ORCHESTRATION, program_sha256=digest(program),
                                   bindings=[], ownership='copy-in-copy-out', max_call_depth=8))


def choices(revision):
    return [dict(region=7, mask=1, priority=3, implementation='original'),
            dict(region=7, mask=2, priority=4, implementation='uil', package=revision)]
