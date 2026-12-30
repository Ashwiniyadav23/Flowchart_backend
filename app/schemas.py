from pydantic import AwareDatetime, BaseModel, EmailStr, Field, model_validator

def half(v):
    return (v * 2) == int(v * 2)

class Login(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)

class Student(Login):
    name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)

class Criterion(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=1000)
    marks: float = Field(gt=0, le=1000)

class Question(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=4000)
    max_marks: float = Field(gt=0, le=1000)
    criteria: list[Criterion] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def check(self):
        if not all(half(c.marks) for c in self.criteria):
            raise ValueError("Use whole or half marks")
        if sum(c.marks for c in self.criteria) != self.max_marks:
            raise ValueError("Rubric marks must add up to the question's maximum marks")
        if len({c.id for c in self.criteria}) != len(self.criteria):
            raise ValueError("Criterion ids must be unique")
        return self

class Assessment(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    time_limit_min: int = Field(gt=0, le=600)
    deadline: AwareDatetime
    student_emails: list[EmailStr] = []   # empty means every student
    questions: list[Question] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def unique(self):
        if len({q.id for q in self.questions}) != len(self.questions):
            raise ValueError("Question ids must be unique")
        self.student_emails = [e.lower() for e in self.student_emails]
        return self

class Mark(BaseModel):
    id: str
    marks: float = Field(ge=0)
    reason: str = Field(max_length=2000)

class Override(BaseModel):
    criteria: list[Mark]
    feedback: str = Field("", max_length=4000)
