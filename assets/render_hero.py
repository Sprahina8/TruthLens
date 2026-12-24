"""Blender scene source: run with blender -b -t 6 -P assets/render_hero.py."""
import bpy
import math
from mathutils import Vector
from pathlib import Path

out = Path(__file__).resolve().parent
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.samples = 40
scene.cycles.use_denoising = False
scene.render.resolution_x = 1000
scene.render.resolution_y = 620
scene.render.resolution_percentage = 100
scene.world = bpy.data.worlds.new('Night studio')
scene.world.use_nodes = True
scene.world.node_tree.nodes['Background'].inputs[0].default_value = (0.035, 0.08, 0.12, 1)
scene.world.node_tree.nodes['Background'].inputs[1].default_value = 0.35

def mat(name, color, metallic=0, roughness=.35, emission=0, transmission=0):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color,1)
    m.use_nodes = True
    p = m.node_tree.nodes['Principled BSDF']
    for k,v in {'Base Color':(*color,1),'Metallic':metallic,'Roughness':roughness,
                'Emission Color':(*color,1),'Emission Strength':emission,
                'Transmission Weight':transmission}.items():
        p.inputs[k].default_value=v
    return m

ink = mat('Midnight graphite', (.021,.050,.076), .79,.28)
titanium = mat('Brushed blue titanium', (.21,.39,.46), .88,.24)
turq = mat('Ion turquoise', (.045,.55,.51), .34,.22,1.35)
soft = mat('Ocean starlight', (.044,.23,.29), .4,.26,.8)
lens = mat('Teal optical glass', (.10,.39,.37), .19,.14,0,.50)
floor = mat('Studio floor', (.012,.031,.043), .17,.32)

root=bpy.data.objects.new('Optical assembly',None)
scene.collection.objects.link(root)
root.location=(0,0,1.52)
root.rotation_euler=Vector((.17,-.94,.30)).to_track_quat('Z','Y').to_euler()

def surfaced(name, material, parent=True):
    o=bpy.context.object
    o.name=name
    if parent: o.parent=root
    o.data.materials.append(material)
    for p in o.data.polygons: p.use_smooth=True
    return o

def ring(name,r,t,z,material,major=96):
    bpy.ops.mesh.primitive_torus_add(major_segments=major, minor_segments=14, location=(0,0,z),
                                  major_radius=r,minor_radius=t)
    return surfaced(name,material)

def disk(name,r,depth,z,material):
    bpy.ops.mesh.primitive_cylinder_add(vertices=96,radius=r,depth=depth, location=(0,0,z))
    o=surfaced(name,material)
    m=o.modifiers.new('Machined edge','BEVEL')
    m.width=.030; m.segments=3
    o.modifiers.new('Face normals','WEIGHTED_NORMAL')
    return o

disk('Lens barrel',1.10,.49,0,ink)
disk('Front mount',1.15,.09,.22,titanium)
disk('Interior seal',1.02,.10,.27,ink)
for z in [-.19,-.12,.03,.12]:
    ring('Machined groove',1.105,.012,z,titanium)
ring('Front luminous rim',1.01,.017,.327,turq)
ring('Inner optical seat',.89,.033,.332,titanium)
ring('Optical seal',.84,.013,.332,soft)
bpy.ops.mesh.primitive_uv_sphere_add(segments=64,ring_count=32,location=(0,0,.30))
o=surfaced('Curved optical element',lens)
o.scale=(.82,.82,.15)
disk('Coated inner aperture',.69,.035,.15,ink)
ring('Aperture halo',.44,.010,.182,soft)

for i in range(46):
    phi=i*math.tau/46
    n=1.067
    bpy.ops.mesh.primitive_cube_add(size=1,location=(n*math.cos(phi),n*math.sin(phi),.287))
    o=surfaced('Calibration tick',turq if i%8==0 else ink)
    o.scale=(.066 if i%8==0 else .035,.012,.008)
    o.rotation_euler.z=phi

for j in range(2):
    orbit=ring('Floating data orbit',1.46+j*.24,.009,.025-j*.24,soft)
    orbit.rotation_euler.x=math.radians(19+j*18)
    orbit.rotation_euler.y=math.radians(7+j*34)
    for i in range(3):
        q=math.radians(30+i*112+j*65)
        orbit_r=1.46+j*.24
        where=orbit.rotation_euler.to_matrix() @ Vector((orbit_r*math.cos(q),orbit_r*math.sin(q),0))
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16,ring_count=8, radius=.026+.008*(i==0),location=tuple(where+orbit.location))
        surfaced('Signal point',turq)

bpy.ops.mesh.primitive_plane_add(size=200,location=(0,0,-.05))
surfaced('Backdrop',floor,False)

def aimed(o,target):
    o.rotation_euler=(Vector(target)-o.location).to_track_quat('-Z','Y').to_euler()

def light(name,where,color,power,size,target=(0,0,1.25)):
    bpy.ops.object.light_add(type='AREA',location=where)
    o=bpy.context.object
    o.name=name; o.data.color=color; o.data.energy=power; o.data.shape='DISK'; o.data.size=size
    aimed(o,target)

light('Ice key', (-3,-4,6), (.65,.88,1), 700,4)
light('Teal edge', (3,1.4,4), (.14,.86,.73), 1200,3)
light('Blue separation',(-4,3,2),(.24,.50,1),600,2)
light('Soft face', (3,-4,2),(.53,.77,1),135,2)
bpy.ops.object.camera_add(location=(4.0,-6.2,3.1))
cam=bpy.context.object
cam.data.type='ORTHO'
cam.data.ortho_scale=5.1
aimed(cam,(0,0,1.36))
scene.camera=cam
scene.view_settings.view_transform='AgX'
scene.render.image_settings.file_format='PNG'
scene.render.filepath=str(out/'hero-lens.png')
bpy.ops.wm.save_as_mainfile(filepath=str(out/'TruthLens-Lens.blend'),compress=True)
bpy.ops.render.render(write_still=True)
