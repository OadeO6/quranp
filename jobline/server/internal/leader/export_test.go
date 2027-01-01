package leader

const (
	// StopsWithin is how long a copy may lead after the last answer about its lock.
	StopsWithin = checkEvery + answerIn
	// FreedAfter is how long after that Postgres frees the lock by itself at the earliest.
	FreedAfter = goneAfter + goneTries*goneAgain
)
