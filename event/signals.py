from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from .models import Problem
from .testcase_storage import rebuild_problem_directory_staged, remove_problem_directory


@receiver(pre_save, sender=Problem)
def capture_previous_problem_folder(sender, instance, **kwargs):
    """Track prior storage_folder before saving so slug/folder changes clean up cleanly."""
    if not instance.pk:
        instance._previous_storage_folder = None
        return
    prev = Problem.objects.filter(pk=instance.pk).values('storage_folder', 'slug').first()
    instance._previous_storage_folder = (prev['storage_folder'] or prev['slug']) if prev else None


@receiver(post_save, sender=Problem)
def sync_problem_directory_on_save(sender, instance, created, **kwargs):
    """Ensure every problem has an initialized directory and init.yml on disk."""
    old_folder = getattr(instance, '_previous_storage_folder', None)
    new_folder = instance.folder_name
    if created or old_folder != new_folder or instance.test_cases.exists():
        # Update init.yml metadata (title, limits, slug) or move directory if needed
        rebuild_problem_directory_staged(
            instance,
            old_folder_name=old_folder if old_folder and old_folder != new_folder else None,
        )


@receiver(post_delete, sender=Problem)
def cleanup_problem_directory_on_delete(sender, instance, **kwargs):
    """Remove problem test-case directory when Problem is deleted."""
    remove_problem_directory(instance)
