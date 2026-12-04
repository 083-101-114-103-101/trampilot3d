#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "RouteData.h"
#include "TrampilotTraffic.generated.h"

class ATramPawn;
class ATrampilotRoute;
class UInstancedStaticMeshComponent;
class UStaticMeshComponent;

/**
 * Life on the street: parked cars on the city's real parking spaces, cars driving on the streets open to them,
 * people walking on the pavements and waiting at the stops, and a tram coming the other way.
 *
 * Everything is placed from Content/Data/Traffic_*.json (Tools/zurich/build_traffic.py). The cars replay drives
 * recorded with the traffic simulator SUMO (Tools/zurich/build_sumo.py): they keep their lanes, queue and give
 * way as in the simulation, and are held back when the player's tram is in their way. Without a recording they
 * wander over the street network. People wander over the pavement network.
 * Cars are instances of the models in /Game/Street (Tools/build-street-life.py). People are MakeHuman
 * characters cut into rigid parts where their skeleton bends (Tools/build-people.py, /Game/People); the parts
 * are instances that are posed here, so a few hundred people walk without skeletal animation.
 *
 * Command line: -NoTraffic switches it all off, -Cars=40 and -People=120 change the numbers.
 */
UCLASS()
class TRAMPILOT_API ATrampilotTraffic : public AActor
{
	GENERATED_BODY()

public:
	ATrampilotTraffic();

	virtual void BeginPlay() override;
	virtual void Tick(float DeltaSeconds) override;

	/** The next signal for a tram on Track whose front is at Distance (cm): how far it is (cm) and whether it shows stop. */
	bool GetNextTramSignal(int32 Track, double Distance, double& OutAhead, bool& bOutStop) const;
	/** How many people are still on their way to the player's tram's doors (or about to set off for them). */
	int32 GetPeopleBoarding() const;
	/** How many of the other trams pull away (draw full current) within Reach cm of Where. */
	int32 GetTramsPulling(const FVector& Where, double Reach) const;
	/** How loud the cars driving near Where are (0 quiet .. about 1 for one passing close at 50 km/h). */
	double GetCarNoise(const FVector& Where) const;

	/** Cars driving around. */
	UPROPERTY(EditAnywhere, Category = "Traffic")
	int32 NumCars = 26;

	/** People walking on the pavements (the people waiting at stops come on top). */
	UPROPERTY(EditAnywhere, Category = "Traffic")
	int32 NumWalkers = 70;

	/** Trams of other courses on the tracks the player is not on. */
	UPROPERTY(EditAnywhere, Category = "Traffic")
	bool bOtherTrams = true;

private:
	struct FCar
	{
		int32 Edge = 0;
		bool bForward = true;
		double S = 0.0;          // metres from the edge's first point
		double Speed = 0.0;      // m/s
		double Pace = 1.0;       // how briskly this driver drives
		int32 Model = 0;
		int32 Instance = 0;
		bool bPlaced = false;    // has a position of its own yet
		// a recorded drive (SUMO): which one, how long it has been held back, how fast its clock runs
		int32 Drive = INDEX_NONE;
		double Delay = 0.0;
		double Rate = 1.0;
		bool bActive = false;
		FLinearColor Paint = FLinearColor::Gray;
		uint32 Seed = 0;
		double LastSpeed = 0.0;  // m/s a frame ago: braking lights the brake lamps
		float Lamps = 1.0f;      // custom data 7: 1 driving, 2 braking or standing
		float Blink = 0.0f;      // custom data 4: indicator, -1 left, +1 right
		double Odometer = 0.0;   // custom data 5: metres driven (the wheels turn by it)
		double Pitch = 0.0;      // degrees: the body dips forward when braking, sits back when pulling away
		double Roll = 0.0;       // degrees: the body leans out of a curve
		FVector LastForward = FVector::ForwardVector;
		double BodySpeed = 0.0;  // speed a frame ago, for the body (wandering cars)
		FVector Position = FVector::ZeroVector;   // world
		FVector Forward = FVector::ForwardVector;
	};

	struct FPerson
	{
		bool bWaiting = false;
		int32 Edge = 0;
		bool bForward = true;
		double S = 0.0;
		double Pace = 1.3;       // m/s when walking freely
		double Speed = 0.0;      // m/s now
		double Side = 0.0;       // metres to the right of the pavement line
		double Phase = 0.0;      // of the walking cycle
		double Height = 1.0;     // scale of this person against the body it is made of
		double Girth = 1.0;
		int32 Body = 0;          // which of the Bodies
		int32 Instance = 0;      // its number among the people of that body
		bool bPhone = false;
		uint32 Seed = 0;
		FVector Position = FVector::ZeroVector;   // world, feet
		FVector Forward = FVector::ForwardVector;
		// someone waiting at a stop boards when the player's tram opens its doors there
		enum EBoard : uint8 { Waits, WalksToDoor, Aboard, WalksBack };
		EBoard Board = Waits;
		FVector Home = FVector::ZeroVector;
		FVector HomeForward = FVector::ForwardVector;
		FVector Door = FVector::ZeroVector;
		double Since = 0.0;      // seconds in the current state
		int32 Seat = INDEX_NONE; // where it sits in the player's tram while aboard
		int32 Stand = INDEX_NONE; // where it stands when no seat was free
		bool bVisitor = false;   // got off at another stop and walks away; goes back to waiting at its own stop later
		// a walker who gets off the player's tram: waits inside for a turn at the door, then walks to the pavement
		bool bAlighting = false;
		double DoorWait = 0.0;
		FVector AlightTo = FVector::ZeroVector;
		int32 AlightEdge = 0;
		double AlightS = 0.0;
	};
	bool bDoorsWereOpen = false;
	void LetPassengersOff(const TArray<FVector>& Doors);
	void UpdateBoarding(FPerson& Person, float DeltaSeconds, const TArray<FVector>& Doors, bool bDoorsOpen);
	/** The player's tram's seats in the world this frame, and who sits where (index into People, or none). */
	TArray<FTransform> TramSeats;
	TArray<FTransform> TramStands;
	TArray<int32> StandTaker;
	TArray<int32> SeatTaker;
	int32 PeopleStillInDoorway = 0;   // getting off, not yet out of the door

	struct FOtherTram
	{
		int32 Track = 0;
		double Distance = 0.0;   // cm, front
		double Speed = 0.0;      // m/s
		double Wait = 0.0;       // seconds left at a stop
		int32 NextStop = 0;
		int32 FirstModule = 0;   // in TramModules
		bool bPulling = false;   // gaining speed this frame
	};

	enum EPart : int32 { Torso, Hips, Head, UpperArmL, UpperArmR, ForearmL, ForearmR, ThighL, ThighR, ShinL, ShinR, NumParts };

	/** One of the characters of Content/Data/People.json: where its joints are (cm, at its own size). */
	struct FBody
	{
		FString Name;
		bool bWoman = false;
		double Height = 175.0;
		double PivotAboveHip = 9.0, HipHalf = 10.0, HipForward = 3.0;
		double Thigh = 42.0, Shin = 50.0;
		double ShoulderRise = 37.0, ShoulderHalf = 17.0, ShoulderForward = 4.0, UpperArm = 26.0;
		double NeckRise = 46.0, NeckForward = 3.0;
		double ArmSplay = 0.11, ElbowRest = 0.15;      // radians
		int32 Count = 0;                               // people made of this body
	};
	TArray<FBody> Bodies;
	bool LoadBodies();

	UPROPERTY(VisibleAnywhere, Category = "Traffic")
	TObjectPtr<USceneComponent> SceneRoot;

	UPROPERTY(Transient)
	TArray<TObjectPtr<UInstancedStaticMeshComponent>> CarInstances;

	UPROPERTY(Transient)
	TArray<TObjectPtr<UInstancedStaticMeshComponent>> PartInstances;

	UPROPERTY(Transient)
	TArray<TObjectPtr<UStaticMeshComponent>> TramModules;

	UPROPERTY(Transient)
	TArray<TObjectPtr<UStaticMeshComponent>> OtherTramDoors;

	FTrafficData Data;
	TWeakObjectPtr<ATrampilotRoute> Route;
	TWeakObjectPtr<ATramPawn> Tram;
	TArray<FCar> Cars;
	TArray<FPerson> People;
	TArray<FOtherTram> OtherTrams;
	TArray<TArray<FTransform>> CarTransforms;     // per model
	TArray<TArray<FTransform>> PartTransforms;    // per body and part: [Body * NumParts + Part][Instance]
	/** Umbrellas: one per person, held up in the rain by most of those out walking or waiting. */
	TObjectPtr<UInstancedStaticMeshComponent> UmbrellaInstances;
	TArray<FTransform> UmbrellaTransforms;
	UPROPERTY(Transient) TObjectPtr<UInstancedStaticMeshComponent> BagInstances;
	TArray<FTransform> BagTransforms;
	UPROPERTY(Transient) TObjectPtr<UInstancedStaticMeshComponent> PhoneInstances;
	TArray<FTransform> PhoneTransforms;
	TWeakObjectPtr<class ATrampilotWeather> Weather;
	void UpdateUmbrellas();
	void UpdateBags();
	void UpdateSignalGlow();
	UPROPERTY(Transient) TArray<TObjectPtr<class UPointLightComponent>> SignalGlow;
	TArray<FLinearColor> SignalColour;
	double NextSignalGlow = 0.0;
	bool BlockedByPerson(const FVector& Position, const FVector& Forward, double Reach) const;
	/** Points on the track from the front of the player's tram forwards, and along its body (world). */
	TArray<FVector> TramAhead;
	TArray<FVector> TramBody;
	bool bTramMoving = false;

	void SpawnParkedCars();
	void SpawnCars();
	void SpawnPeople();
	void SpawnOtherTrams();
	void UpdateTramZones();
	void UpdateCars(float DeltaSeconds);
	void UpdateRecordedCars(float DeltaSeconds);
	double LoopTime = 0.0;
	TArray<double> SignalRequest;   // per tram signal: when a tram announced itself (LoopTime), -1 none
	/** Recorded cars share a small pool of instances per model: the free places in it. Only the cars on the road
	 *  have an instance, so few instances change from frame to frame (which is what the shadows pay for). */
	TArray<TArray<int32>> FreeCarSlots;

	/** Traffic lights: per signal the three lit lamps (red, yellow, green), shown as its programme says. */
	UPROPERTY(Transient)
	TArray<TObjectPtr<UStaticMeshComponent>> SignalLamps;
	void SpawnSignals();
	void UpdateSignals();
	/** Signals for the tram: per signal the bar across (stop) and the upright bar (go). */
	UPROPERTY(Transient)
	TArray<TObjectPtr<UStaticMeshComponent>> TramSignalBars;
	double PlayerDistanceBefore = -1.0;
	bool TramSignalShowsStop(int32 Index) const;
	void UpdatePeople(float DeltaSeconds);
	void UpdateOtherTrams(float DeltaSeconds);
	void PoseFigure(const FPerson& Person, int32 Index, double Time, const FTransform* Seat = nullptr);
	FVector ToWorld(const FVector& Local) const;

	/** True if something at Position heading Forward has to stop for a tram within Reach (cm). */
	bool BlockedByTram(const FVector& Position, const FVector& Forward, double Reach) const;
	UInstancedStaticMeshComponent* MakeInstances(const TCHAR* MeshName, const TCHAR* Label, bool bMoving, const TCHAR* Folder = TEXT("Street"));
};
