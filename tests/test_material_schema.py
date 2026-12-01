"""Audited channel semantics and CPU-side flow math, without Blender."""
import importlib.util
from pathlib import Path
import unittest

path=Path(__file__).resolve().parents[1]/'sr_impex/utilities/material_schema.py'
spec=importlib.util.spec_from_file_location('material_schema_under_test',path)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class MaterialSchemaTests(unittest.TestCase):
    def test_engine_catalog_and_namespaces(self):
        self.assertEqual(len(m.catalog()),57)
        self.assertEqual(len({entry['id'] for entry in m.catalog()}),56)
        self.assertEqual(m.parameter_name('Default','texture',m.PARAM_ID),'ParamMap')
        self.assertEqual(m.parameter_name('DiffuseSpecular','texture',m.PARAM_ID),'SpecularMap')
        self.assertEqual(m.parameter_name('Default','scalar',0x63737438),'WindResponse')
        self.assertNotEqual(m.parameter_name('VolumetricFog','scalar',0x63737438),'WindResponse')

    def test_blue_is_fluid_mask_in_flow_permutation(self):
        value=m.parameter_values((.1,.2,.3,.4),fluid=True)
        self.assertEqual(value,{'smoothness':.1,'metalness':.2,'flow_mask':.3,'emissivity':.4})
        self.assertNotIn('reflectivity',value)
        self.assertEqual(m.parameter_values((.1,.2,.3,.4))['reflectivity'],.3)

    def test_billboard_mask_is_not_default_scratch(self):
        routes=m.preview_texture_routes('Billboard')
        self.assertEqual(routes['Color Map'],m.COLOR_ID)
        self.assertEqual(routes['Mask Alpha'],m.SCRATCH_ID)
        self.assertNotIn('Scratch Alpha',routes)
        self.assertNotIn('Mask Alpha',m.preview_texture_routes('Default'))
        self.assertEqual(m.preview_texture_routes('Default')['Scratch Alpha'],m.SCRATCH_ID)
        self.assertNotIn('Mask Alpha',m.preview_texture_routes('ParticleSystem'))

    def test_engine_default_ranges(self):
        scalars={row['name']:row for row in m.schema(name='Default')['parameters']['scalar']}
        self.assertEqual(scalars['RefractionScale']['max'],10.)
        self.assertEqual(scalars['WindResponse']['max'],.1)
        self.assertEqual(scalars['SpecularScale']['default'],1.5)

    def test_unsigned_ids_and_masks_roundtrip(self):
        self.assertEqual(m.signed16(0xf8f0),-1808)
        self.assertEqual(m.signed32(0x80000001)&0xffffffff,0x80000001)
        self.assertEqual(m.registered_mask('Default'),0x00370003)
        self.assertEqual(m.registered_mask('Fluid'),0x00030000)

    def test_flow_is_clamped_random_walk_not_sine(self):
        speed,offset=m.flow_step((0,0,0,2),(0,0,0,0),(-1,-1,-1,0),(1,1,1,0),
                                (10,20,-30,100),(2,3,4,5),2.,1.)
        self.assertEqual(speed,(1,1,-1,2))
        self.assertEqual(offset,(2,3,-4,10))

    def test_fixed_speed_integrates_and_scrubs_repeatably(self):
        values=m.flow_timeline(30,30,(.2,.4,.6,0),(.2,.4,.6,0),(0,0,0,0),(1,1,1,0),seed=3)
        for actual,wanted in zip(values[-1],(.2,.4,.6,0)):self.assertAlmostEqual(actual,wanted)
        self.assertEqual(values,m.flow_timeline(30,30,(.2,.4,.6,0),(.2,.4,.6,0),(0,0,0,0),(1,1,1,0),seed=3))

    def test_octave_weights_and_refraction_neutral(self):
        self.assertAlmostEqual(m.fluid_lookup_u(1,1,1),1.)
        self.assertEqual(m.refraction_offset((.5,.5),10),(0.,0.))
        self.assertEqual(m.refraction_offset((1.,0.),2),(1./256.,-1./256.))


if __name__=='__main__':unittest.main()
