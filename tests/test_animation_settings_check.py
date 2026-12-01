"""Artist diagnostics preserve opaque data, valid silence and clip references."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import unittest
spec=importlib.util.spec_from_file_location('animation_settings_check',Path(__file__).resolve().parents[1]/'sr_impex/utilities/animation_settings_check.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
check=module.check_settings
def animations(weights):
    return {'mode_keys':[{'role':'Idle','special_mode':0,'variants':[
        {'file':f'idle{i}.ska','weight':weight,'start':0.,'end':1.} for i,weight in enumerate(weights)]}]}
def effects(weights,kind=0):
    return {'effects':[{'action':'attack.ska','keyframes':[{'time':.5,'keyframe_type':kind,
        'variants':[{'name':f'file{i}.wav','weight':weight} for i,weight in enumerate(weights)]}]}]}
class Checks(unittest.TestCase):
    def test_valid_animation_percentages_and_opaque_data_remain_unchanged(self):
        blob=animations([40,30,30]);blob['opaque']={'words':[77,88]};before=deepcopy(blob)
        self.assertEqual(check(blob,'AnimationSetJSON'),[]);self.assertEqual(blob,before)
    def test_animation_percentages_are_reviewed_without_normalizing(self):
        for weights,total in (([4,3,3],10),([100,100],200),([0],0)):
            blob=animations(weights);before=deepcopy(blob)
            result=check(blob,'AnimationSetJSON')
            self.assertEqual(result[0][0],'WARNING');self.assertIn(str(total)+'%',result[0][1])
            self.assertEqual(blob,before)
    def test_unassigned_placeholders_and_unloaded_external_clips_are_valid(self):
        blob=animations([100]);blob['mode_keys'][0]['variants'].append({'file':'','weight':100})
        self.assertEqual(check(blob,'AnimationSetJSON'),[])
        self.assertEqual(check({'mode_keys':[]},'AnimationSetJSON'),[])
    def test_invalid_ranges_and_nan_are_errors(self):
        blob=animations([100]);v=blob['mode_keys'][0]['variants'][0]
        v['start']=.9;v['end']=.1
        self.assertTrue(any(level=='WARNING' and 'Range End' in text for level,text in check(blob,'AnimationSetJSON')))
        v['end']=float('nan')
        self.assertTrue(any('finite' in text for _,text in check(blob,'AnimationSetJSON')))
    def test_effect_silence_is_valid_and_overfull_chances_are_reviewed(self):
        for weights in ([4,3,3],[25],[100]):self.assertEqual(check(effects(weights),'EffectSetJSON'),[])
        self.assertTrue(any(level=='WARNING' and 'later resources' in text
            for level,text in check(effects([100,100]),'EffectSetJSON')))
    def test_sound_pitch_and_missing_resources_have_actionable_messages(self):
        blob=effects([100]);event=blob['effects'][0]['keyframes'][0]
        event['pitch_shift_min']=-1.;event['variants'][0]['name']=''
        text=' '.join(message for _,message in check(blob,'EffectSetJSON'))
        self.assertIn('positive playback',text);self.assertIn('Effect Selector',text)
    def test_event_time_offset_and_bad_structure_do_not_crash(self):
        cases=[{'effects':'bad'},{'effects':[None]},{'effects':[{'keyframes':'bad'}]},
               {'effects':[{'keyframes':[{'offset':[1,2],'variants':[None]}]}]}]
        for blob in cases:self.assertTrue(check(blob,'EffectSetJSON'))
        blob=effects([100],kind=1);event=blob['effects'][0]['keyframes'][0];event['time']=1.5;event['offset']=[0,float('inf'),0]
        result=check(blob,'EffectSetJSON')
        self.assertTrue(any('outside the clip' in text for _,text in result))
        self.assertTrue(any(level=='ERROR' for level,_ in result))
    def test_chances_reject_fractional_negative_and_unbounded_numbers(self):
        for value in (-1,2.5,True,float('inf'),10**1000):
            self.assertTrue(any(level=='ERROR' for level,_ in check(animations([value]),'AnimationSetJSON')))
    def test_inactive_fields_are_preserved_without_false_diagnostics(self):
        sound=effects([100]);sound['effects'][0]['keyframes'][0]['offset']=[float('nan')]*3
        self.assertEqual(check(sound,'EffectSetJSON'),[])
        fade=effects([100],kind=3);event=fade['effects'][0]['keyframes'][0]
        event.update(offset=[.2,float('nan'),float('nan')],volume=float('nan'),pitch_shift_min=float('nan'))
        self.assertEqual(check(fade,'EffectSetJSON'),[])
