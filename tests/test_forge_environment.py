"""Shipped Forge ray syntax, coordinate conversion and safe shader denominators."""
from pathlib import Path
import importlib.util,sys,unittest
spec=importlib.util.spec_from_file_location('forge_environment',Path(__file__).resolve().parents[1]/'sr_impex/utilities/forge_environment.py')
forge=importlib.util.module_from_spec(spec);sys.modules[spec.name]=forge;spec.loader.exec_module(forge)
XML='''<RenderSettings><Lighting><CloudShadows texture="cloud.tga" distortionTexture="dist.tga" tiling="200" scrollSpeed="0.3,0.2" ProjectionDirection="50,80,-10" distortion="3.0,3.0" /></Lighting>
<lightrays><Sun Position="1500,2700,1000" Color_Red="1.5" Color_Green="1.3" Color_Blue="0.7" Intensity="1.0" Glow="0.3"/>
<Ray MinSize="0.3qqq" MaxSize="6.8" GroundDistance="44" MinScreenDistance="65" FullVisibleStart="100" FullVisibleEnd="101" MaxScreenDistance="102" Texture="ray.tga"/><Positions RaysPerTile="30"/></lightrays></RenderSettings>'''
class Library:
    def __init__(self,xml=XML):self.xml=xml
    def resolve(self,name):return type('Asset',(),{'source':Path('forge.xml'),'read':lambda _:self.xml.encode()})()
class ForgeSettings(unittest.TestCase):
    def test_shipped_numeric_suffix_and_separate_ray_sun(self):
        ray=forge.read_rays(Library())
        self.assertEqual((ray.min_size,ray.max_size,ray.count),(.3,6.8,30))
        self.assertEqual(ray.screen_distance,(65.,100.,101.,102.))
        self.assertEqual(forge.game_direction(ray.position),(-1000.,1500.,2700.))
        self.assertEqual(ray.color,(1.5,1.3,.7))
        self.assertEqual(ray.cloud_scroll,(.3,.2))
    def test_zero_density_and_invalid_fade_ranges(self):
        self.assertEqual(forge.read_rays(Library(XML.replace('RaysPerTile="30"','RaysPerTile="0"'))).count,0)
        for old,new in (('GroundDistance="44"','GroundDistance="0"'),('FullVisibleStart="100"','FullVisibleStart="65"'),('ProjectionDirection="50,80,-10"','ProjectionDirection="50,0,-10"')):
            with self.assertRaises(ValueError):forge.read_rays(Library(XML.replace(old,new)))
