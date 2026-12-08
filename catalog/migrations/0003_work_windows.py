from datetime import date

from django.db import migrations, models


def convert_schedule(apps, schema_editor):
    using = schema_editor.connection.alias
    rules = apps.get_model('catalog', 'AvailabilityRule').objects.using(using)
    windows = apps.get_model('catalog', 'OpeningWindow').objects.using(using)

    rules.filter(active=False).delete()
    windows.filter(active=False).delete()
    windows.filter(rule__mode='day').delete()
    # В этих окнах раньше не было доступных стартов.
    windows.filter(rule__mode='slots').exclude(slots__active=True).delete()
    rules.exclude(mode='day').filter(windows__isnull=True).delete()
    windows.filter(rule__mode='slots').update(has_slots=True)

    for rule in rules.iterator():
        rule.weekday_chars = ''.join(str(day) for day in sorted(rule.weekdays))
        rule.endless = rule.start_date is None and rule.end_date is None
        if rule.start_date is None and rule.end_date is not None:
            rule.start_date = date.min
        rule.save(using=using, update_fields=['weekday_chars', 'endless', 'start_date'])


class Migration(migrations.Migration):
    dependencies = [('catalog', '0002_remove_offer_demo_key')]

    operations = [
        migrations.AddField(
            model_name='availabilityrule', name='weekday_chars',
            field=models.CharField('Дни недели', max_length=7, default='0123456'),
        ),
        migrations.AddField(
            model_name='availabilityrule', name='endless',
            field=models.BooleanField('Бессрочно', default=False, blank=True),
        ),
        migrations.AddField(
            model_name='openingwindow', name='has_slots',
            field=models.BooleanField('Слотовое окно', default=False, blank=True),
        ),
        # Ручные сеансы не восстанавливаются: теперь сетка строится из длительности варианта.
        migrations.RunPython(convert_schedule),
        migrations.DeleteModel(name='VisitSlot'),
        migrations.RemoveConstraint(model_name='availabilityrule', name='rule_date_order'),
        migrations.RemoveConstraint(model_name='availabilityrule', name='rule_known_mode'),
        migrations.RemoveConstraint(model_name='openingwindow', name='window_unique_start'),
        migrations.RemoveField(model_name='availabilityrule', name='weekdays'),
        migrations.RenameField(model_name='availabilityrule', old_name='weekday_chars', new_name='weekdays'),
        migrations.RemoveField(model_name='availabilityrule', name='mode'),
        migrations.RemoveField(model_name='availabilityrule', name='active'),
        migrations.RemoveField(model_name='openingwindow', name='active'),
        migrations.RenameModel(old_name='OpeningWindow', new_name='WorkWindow'),
        migrations.RenameField(model_name='workwindow', old_name='has_slots', new_name='slots'),
    ]
