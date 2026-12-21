"""Installation/update preservation checks in temporary directories only."""
from pathlib import Path
import contextlib,io,os,runpy,tempfile,unittest

ROOT=Path(__file__).resolve().parents[1]
install=runpy.run_path(str(ROOT/'install_local.py'))
update=runpy.run_path(str(ROOT/'update_local.py'))


class SyncChecks(unittest.TestCase):
    def source(self,base):
        source=base/'release';source.mkdir()
        for directory in ['vm-source','experiments','dashboard','c1']:(source/directory).mkdir()
        for name in ['run.sh','setup.sh','requirements.txt','README.md','install_local.py','update_local.py','OPERATE.md','dashboard_preview.py',
                     'vm-source/rest_api_controller.py','vm-source/custom_topology.py',
                     'experiments/grid_demo.py','dashboard/serve.py']:
            (source/name).write_text('fixture data\n')
        return source

    def test_fresh_install_copies_runtime_but_not_caches_or_secrets(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);source=self.source(base);target=base/'project'
            (source/'experiments/__pycache__').mkdir();(source/'experiments/__pycache__/x.pyc').write_bytes(b'cache')
            (source/'experiments/.aws').mkdir();(source/'experiments/.aws/credentials').write_text('test fixture')
            with contextlib.redirect_stdout(io.StringIO()):install['install_project'](source,target)
            for name in ('OPERATE.md','dashboard_preview.py'):
                self.assertEqual((target/name).read_bytes(),(source/name).read_bytes())
            self.assertEqual((target/'vm-source/rest_api_controller.py').read_bytes(),(source/'vm-source/rest_api_controller.py').read_bytes())
            self.assertFalse((target/'experiments/__pycache__').exists());self.assertFalse((target/'experiments/.aws').exists())

    def test_install_refuses_existing_target_without_changes(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);source=self.source(base);target=base/'project';target.mkdir();(target/'keep').write_text('old')
            with self.assertRaises(SystemExit):install['install_project'](source,target)
            self.assertEqual((target/'keep').read_text(),'old')

    def test_install_refuses_source_symlinks(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);source=self.source(base);(source/'experiments/external').symlink_to(base)
            with self.assertRaises(SystemExit):install['install_project'](source,base/'project')

    def test_update_saves_both_result_versions_and_reuses_identical_import(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);project=base/'project';project.mkdir();source=base/'incoming.json';source.write_text('new')
            dest=project/'result.json';dest.write_text('old')
            self.assertEqual(update['copy_file'](source,dest,project,preserve_existing=True),'conflict_saved')
            self.assertEqual(dest.read_text(),'old');copies=list(project.glob('result.incoming-*.json'))
            self.assertEqual(len(copies),1);self.assertEqual(copies[0].read_text(),'new')
            self.assertEqual(update['copy_file'](source,dest,project,preserve_existing=True),'unchanged')
            self.assertEqual(len(list(project.glob('result.incoming-*.json'))),1)

    def test_updater_preserves_every_old_controller_backup(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);folder=base/'backups';folder.mkdir();old=[]
            for i in range(7):
                p=folder/('controller-before-sync-old-%d.py'%i);p.write_text(str(i));old.append(p)
            source=base/'new.py';current=base/'current.py';source.write_text('new');current.write_text('old')
            backup=update['backup_controller'](source,current,folder)
            self.assertEqual(backup.read_text(),'old');self.assertTrue(all(p.exists()for p in old))
            self.assertEqual(len(list(folder.iterdir())),8)

    def test_updater_refuses_destination_outside_project(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);project=base/'project';project.mkdir();source=base/'new';source.write_text('new')
            with self.assertRaises(ValueError):update['copy_file'](source,base/'outside',project)

    def test_legacy_exec_uses_project_cwd_without_a_shared_folder(self):
        previous=Path.cwd()
        try:
            os.chdir(ROOT)
            for name in ['grid_demo.py','link_failure_demo.py','hold_down_demo.py','bandwidth_accuracy.py']:
                namespace={'__name__':'legacy_fixture'}
                exec(compile((ROOT/'experiments'/name).read_text(),name,'exec'),namespace)
                self.assertEqual(namespace['EXPERIMENTS'],ROOT/'experiments')
        finally:os.chdir(previous)


if __name__=='__main__':unittest.main()
