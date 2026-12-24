from django.db import models
from django.utils import timezone


class Registration(models.Model):
    dept_choices = (
        ('Computer Science and Engineering', 'Computer Science and Engineering'),
        ('Computer Science and Business Systems', 'Computer Science and Business Systems'),
        ('Information Technology', 'Information Technology'),
        ('Electronics and Communication Engineering', 'Electronics and Communication Engineering'),
        ('Data Science', 'Data Science'),
        ('Master of Computer Applications', 'Master of Computer Applications'),
        ('Electrical and Electronics Engineering', 'Electrical and Electronics Engineering'),
        ('Mechanical Engineering', 'Mechanical Engineering'),
        ('Mechatronics', 'Mechatronics'),
        ('Civil Engineering', 'Civil Engineering'),
    )

    STATUS_CHOICES = (
        ('January Coding Contest', 'January Coding Contest'),
        ('February Coding Contest', 'February Coding Contest'),
        ('March Coding Contest', 'March Coding Contest'),
        ('April Coding Contest', 'April Coding Contest'),
        ('May Coding Contest', 'May Coding Contest'),
        ('June Coding Contest', 'June Coding Contest'),
        ('July Coding Contest', 'July Coding Contest'),
        ('August Coding Contest', 'August Coding Contest'),
        ('September Coding Contest', 'September Coding Contest'),
        ('October Coding Contest', 'October Coding Contest'),
        ('November Coding Contest', 'November Coding Contest'),
        ('December Coding Contest', 'December Coding Contest'),
        ('Ctrl-Alt-Code', 'Ctrl-Alt-Code')
    )

    Certificate_No = models.CharField(max_length=50, null=True, blank=True)
    Name = models.CharField(null=True, max_length=100)
    Reg_No = models.CharField(null=True, max_length=20, help_text='Capital letters, e.g. 20C101')
    Department = models.CharField(max_length=80, choices=dept_choices, default='Computer Science and Engineering', null=True)
    Email_id = models.CharField(null=True, max_length=100, help_text='College Mail ID (@student.tce.edu)')
    Phone_No = models.CharField(null=True, blank=True, max_length=50)
    Hacker_Rank_Username = models.CharField(null=True, blank=True, max_length=50)
    Attendance = models.BooleanField(default=False)
    Event_Name = models.CharField(max_length=150, default='Ctrl-Alt-Code', null=True)
    Feedback = models.TextField(null=True, blank=True)
    Suggestions = models.CharField(max_length=500, null=True, blank=True, verbose_name="Key takeaways or suggestions")
    problem_solved = models.IntegerField(null=True, blank=True, verbose_name="No of Problems Attempted")
    contest_link = models.URLField(max_length=200, blank=True, default='https://www.hackerrank.com/ctrl-alt-code')
    contest = models.ForeignKey(
        'event.Contest',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='registrations',
        help_text='Linked coding contest when registered for a contest'
    )
    event = models.ForeignKey(
        'event.Event',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='registrations',
        help_text='Linked club event when registered for an event'
    )

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f"{self.Name} - {self.Reg_No} ({self.Event_Name})"


class Certification(models.Model):
    Certificate_No = models.CharField(max_length=50, null=True, blank=True, unique=True)
    Name = models.CharField(null=True, max_length=100)
    Reg_No = models.CharField(null=True, max_length=20, help_text='College Reg Number')
    Email_id = models.CharField(null=True, max_length=100, help_text='College Mail ID')
    Event_Name = models.CharField(max_length=150, default='Ctrl-Alt-Code', null=True, verbose_name="Event/Contest Name")
    Feedback = models.TextField(null=True, blank=True)
    Suggestions = models.CharField(null=True, blank=True, max_length=500, verbose_name="Suggestions for improvement")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at', '-Certificate_No')

    def __str__(self):
        return f"Cert {self.Certificate_No}: {self.Name} - {self.Event_Name}"
