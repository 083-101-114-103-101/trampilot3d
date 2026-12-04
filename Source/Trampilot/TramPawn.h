#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Pawn.h"
#include "TramPawn.generated.h"

class ATrampilotRoute;
class UCameraComponent;
class USpringArmComponent;
class UStaticMeshComponent;

/** One line of driver feedback shown on the HUD. */
struct FTramMessage
{
	FString Text;
	double Time = 0.0;
	bool bWarning = false;
};

/**
 * Placeholder Flexity-style tram (5 modules, about 43 m) that runs along a route track spline.
 * Controls are polled from the keyboard: W/S move the combined power/brake controller,
 * X returns it to neutral, Space is the emergency brake, O opens/closes the doors, V acknowledges the vigilance device,
 * C switches between cab and outside camera, R changes direction at the end of the line, B rings the bell.
 * Sound: motor and rolling noise follow the speed and the controller (sounds from Tools/build-sounds.py);
 * -NoSound switches it off.
 */
UCLASS()
class TRAMPILOT_API ATramPawn : public APawn
{
	GENERATED_BODY()

public:
	ATramPawn();

	virtual void BeginPlay() override;
	virtual void Tick(float DeltaSeconds) override;

	// --- Driving model (SI units) ---
	// The Flexity Zurich: 54.5 t empty, six motors of 110 kW, 2.40 m wide and 3.6 m high.
	UPROPERTY(EditAnywhere, Category = "Tram|Physics") float EmptyMassKg = 54500.0f;
	UPROPERTY(EditAnywhere, Category = "Tram|Physics") float MotorPowerW = 660000.0f;
	UPROPERTY(EditAnywhere, Category = "Tram|Physics") float DrivenShare = 0.75f;          // of the weight stands on driven axles (3 of 4 bogies)
	UPROPERTY(EditAnywhere, Category = "Tram|Physics") float GripDry = 0.30f;              // steel on dry steel
	UPROPERTY(EditAnywhere, Category = "Tram|Physics") float GripWet = 0.19f;              // on wet rails
	UPROPERTY(EditAnywhere, Category = "Tram|Physics") float MaxJerk = 1.1f;               // m/s^3: how fast the pull or the braking may change
	UPROPERTY(EditAnywhere, Category = "Tram|Driving") float MaxTractionAccel = 1.2f;     // m/s^2
	UPROPERTY(EditAnywhere, Category = "Tram|Driving") float TractionFadeSpeed = 7.0f;    // m/s, above this traction falls with 1/v
	UPROPERTY(EditAnywhere, Category = "Tram|Driving") float ServiceBrakeDecel = 1.5f;    // m/s^2
	UPROPERTY(EditAnywhere, Category = "Tram|Driving") float EmergencyBrakeDecel = 2.8f;  // m/s^2
	UPROPERTY(EditAnywhere, Category = "Tram|Driving") float MaxSpeedKmh = 65.0f;
	UPROPERTY(EditAnywhere, Category = "Tram|Driving") float LineSpeedLimitKmh = 50.0f;
	UPROPERTY(EditAnywhere, Category = "Tram|Driving") float ControllerRate = 0.8f;       // controller travel per second while a key is held
	UPROPERTY(EditAnywhere, Category = "Tram|Driving") float StopTolerance = 3.0f;        // m from the stop mark that counts as a good stop

	// --- Read by the traffic: where the tram is on which track ---
	int32 GetTrackIndex() const { return TrackIndex; }
	double GetTrackDistance() const { return Distance; }   // cm along the track spline, front of the tram
	/** The train from the front: which model each module is and how long (cm), from Content/Data/Tram.json. */
	struct FTrainModule { FString Mesh; double Length = 840.0; };
	static const TArray<FTrainModule>& GetTrain();
	static double GetTramLength();   // cm
	static constexpr double ModuleGap = 35.0;       // cm between two modules, bridged by the bellows
	/** Where passengers step in: a point on the platform in front of each door (world). */
	void GetDoorPoints(TArray<FVector>& Out) const;
	/** Called by the traffic when the tram's front passes a signal that shows stop. */
	void SignalPassedAtStop();
	/** Every place to sit in the tram, in the world: at the middle of the cushion's top, X the way the sitter looks. */
	void GetSeats(TArray<FTransform>& Out) const;
	/** Places to stand in the open space inside each door, for passengers who found no seat (world). */
	void GetStandingSpots(TArray<FTransform>& Out) const;
	int32 GetNumSeats() const { return Seats.Num(); }
	double GetSeatAboveFloor() const { return SeatAboveFloor; }
	/** Hangs the door leaves (SM_Tram_Door, two per door of Content/Data/Tram.json) on the five modules of a tram.
	 *  Home: where each leaf is when the doors are shut, in its module's frame; Slide: +1 or -1, the way it opens. */
	static void MakeDoorLeaves(AActor* Owner, const TArray<UStaticMeshComponent*>& Modules,
		TArray<UStaticMeshComponent*>& OutLeaves, TArray<FVector>& OutHome, TArray<float>& OutSlide);
	/** Lights the destination displays of a tram (front, back and the side signs above the doors) with the
	 *  line and where it goes; returns the text components so that they can be changed later. */
	static void MakeDestinationSigns(AActor* Owner, const TArray<UStaticMeshComponent*>& Modules, const FString& Line,
		const FString& Destination, TArray<class UTextRenderComponent*>& OutSigns);
	/** Line 17 on this section: towards the main station on track 0, out to Werdhölzli on track 1. */
	static FString DestinationOfTrack(int32 Track) { return Track == 0 ? TEXT("Bahnhofplatz/HB") : TEXT("Werdh\u00f6lzli"); }
	/** Moves the leaves: Open 0 = shut .. 1 = open. They step out of the body first and then slide along it. */
	static void SetDoorLeaves(const TArray<UStaticMeshComponent*>& Leaves, const TArray<FVector>& Home, const TArray<float>& Slide, float Open);

	// --- Read by the HUD ---
	double GetSpeedKmh() const { return Speed * 3.6; }
	double GetAcceleration() const { return Acceleration; }          // m/s^2, as the passengers feel it
	double GetGradePermille() const { return Grade * 1000.0; }       // rise of the track, + uphill
	bool IsSliding() const { return bSliding; }                      // wheels spinning or sliding on the rails
	bool IsSanding() const { return bSanding; }
	double GetEnergyUsedKWh() const { return EnergyUsedJ / 3.6e6; }
	double GetEnergyFedBackKWh() const { return EnergyFedBackJ / 3.6e6; }
	double GetLineVoltage() const { return LineVoltage; }          // V at the pantograph                      // sand is dropped in front of the wheels
	void SetPassengers(int32 Count) { Passengers = Count; }
	int32 GetPassengers() const { return Passengers; }
	float GetControllerPosition() const { return Controller; }
	bool IsEmergencyBraking() const { return bEmergency; }
	/** The speed limit where the tram is now (km/h): the line's limit, lower through curves, held until the
	 *  whole train has left the curve. */
	double GetSpeedLimitKmh() const;
	/** The lowest limit in the next 150 m, and how far ahead it starts (m); 0 m if it applies already. */
	double GetNextSpeedLimitKmh(double& OutDistanceM) const;
	bool AreDoorsOpen() const { return bDoorsOpen; }
	int32 GetScore() const { return Score; }
	bool HasNextStop() const;
	FString GetNextStopName() const;
	double GetDistanceToNextStop() const;   // m, negative once past the mark
	FString GetDestinationName() const;
	FString GetLineName() const;
	const TArray<FTramMessage>& GetMessages() const { return Messages; }
	double GetGameTime() const;

private:
	UPROPERTY(VisibleAnywhere, Category = "Tram")
	TObjectPtr<USceneComponent> SceneRoot;

	UPROPERTY(VisibleAnywhere, Category = "Tram")
	TObjectPtr<UCameraComponent> CabCamera;

	UPROPERTY(VisibleAnywhere, Category = "Tram")
	TObjectPtr<USpringArmComponent> ChaseArm;

	UPROPERTY(VisibleAnywhere, Category = "Tram")
	TObjectPtr<UCameraComponent> ChaseCamera;

	/** Placeholder boxes per module: body, window band, skirt. Used only when the tram model has not been imported. */
	UPROPERTY(VisibleAnywhere, Category = "Tram")
	TArray<TObjectPtr<UStaticMeshComponent>> ModuleParts;

	/**
	 * One mesh per module from /Game/Tram (SM_Tram_Cab, SM_Tram_Mid, SM_Tram_MidPanto, SM_Tram_Tail), built by
	 * Tools/build-tram.py. Mesh origin: centre of the module at rail level, +X forward.
	 * Positioned in world space every frame so the tram bends in curves.
	 */
	UPROPERTY(VisibleAnywhere, Category = "Tram")
	TArray<TObjectPtr<UStaticMeshComponent>> ModuleMeshes;

	/** Switched on at dusk (see ATrampilotWeather::GetNight). */
	UPROPERTY(VisibleAnywhere, Category = "Tram")
	TArray<TObjectPtr<class USpotLightComponent>> Headlights;

	/** Light in the passenger room, one per module; on from dusk. */
	UPROPERTY(Transient)
	TArray<TObjectPtr<class UPointLightComponent>> RoomLights;

	/** The speed in km/h on the middle screen of the driver's desk. */
	UPROPERTY(VisibleAnywhere, Category = "Tram")
	TObjectPtr<class UTextRenderComponent> SpeedDisplay;
	UPROPERTY(Transient) TObjectPtr<class UTextRenderComponent> CabScreenLeft;
	UPROPERTY(Transient) TObjectPtr<class UTextRenderComponent> CabScreenRight;
	double ScreenRefresh = 0.0;
	int32 ShownSpeed = -1;

	TWeakObjectPtr<class ATrampilotWeather> Weather;
	void UpdateLights();

	// --- Sound ---
	UPROPERTY(VisibleAnywhere, Category = "Tram|Sound") TObjectPtr<class UAudioComponent> MotorSound;
	UPROPERTY(VisibleAnywhere, Category = "Tram|Sound") TObjectPtr<class UAudioComponent> RollSound;
	UPROPERTY(VisibleAnywhere, Category = "Tram|Sound") TObjectPtr<class UAudioComponent> SquealSound;
	UPROPERTY(VisibleAnywhere, Category = "Tram|Sound") TObjectPtr<class UAudioComponent> CitySound;
	UPROPERTY(VisibleAnywhere, Category = "Tram|Sound") TObjectPtr<class UAudioComponent> RainSound;
	UPROPERTY(VisibleAnywhere, Category = "Tram|Sound") TObjectPtr<class UAudioComponent> TrafficSound;
	float TrafficLevel = 0.0f;
	UPROPERTY(Transient) TObjectPtr<class USoundBase> BellSound;
	UPROPERTY(Transient) TObjectPtr<class USoundBase> BrakeSound;
	UPROPERTY(Transient) TObjectPtr<class USoundBase> ChimeSound;
	UPROPERTY(Transient) TObjectPtr<class USoundBase> DoorSound;
	float MotorLevel = 0.0f;
	float RollLevel = 0.0f;
	float SquealLevel = 0.0f;
	double SoundSpeed = 0.0;    // the speed a frame ago, to hear the tram come to a stand
	bool bSound = false;

	// -Shot=<file> -ShotAfter=<seconds>: saves a picture of the view after so many seconds and closes the game.
	// With the engine's -RenderOffscreen this checks the look of the game without a window on the screen.
	FString ShotFile;
	double ShotAt = -1.0;
	double QuitAt = -1.0;
	int32 ShotFrames = 0;
	double ShotSeconds = 0.0;
	// -ShotEvery=<seconds>: a picture every so many seconds as well, numbered (name_01.png ...), for a check of a whole drive
	double ShotEvery = 0.0;
	double NextSeriesShot = 0.0;
	int32 SeriesShots = 0;

	// -AutoDrive: the tram drives itself along the line and serves every stop (a demonstration, and a check of
	// the whole run without anyone at the keyboard)
	bool bAutoDrive = false;
	TWeakObjectPtr<class ATrampilotTraffic> Traffic;
	double AutoTimer = 0.0;
	double AutoHold = 0.0;
	void AutoDrive(float DeltaSeconds);
	void StartSound();
	void UpdateSound(float DeltaSeconds);
	void PlayOnce(USoundBase* Sound, float Volume = 1.0f);

	bool bUseModel = false;
	/** Places to sit (Content/Data/Tram.json): which module, where in it, whether it looks backwards. */
	struct FSeat { int32 Module = 0; FVector Local = FVector::ZeroVector; bool bBackward = false; };
	TArray<FSeat> Seats;
	struct FDoor { int32 Module = 0; FVector Local = FVector::ZeroVector; };
	TArray<FDoor> Doors;
	double SeatAboveFloor = 45.0;
	void LoadSeats();

	UPROPERTY(Transient)
	TArray<TObjectPtr<UStaticMeshComponent>> DoorLeaves;
	TArray<FVector> DoorHome;
	TArray<float> DoorSlide;
	float DoorOpen = 0.0f;      // 0 shut .. 1 open
	int32 CameraMode = 0;   // 0 = cab, 1 = behind the tram, 2 = in front of the tram

	void SetCameraMode(int32 Mode);

	TWeakObjectPtr<ATrampilotRoute> Route;
	int32 TrackIndex = 0;
	double Distance = 0.0;   // cm along the track spline, front of the tram
	double Speed = 0.0;      // m/s
	double Acceleration = 0.0;   // m/s^2 along the track, from all forces
	double DriveEffort = 0.0;    // m/s^2 the motors or brakes are putting out now (follows the controller with a jerk limit)
	double Grade = 0.0;          // rise per metre under the tram
	double CurveRadius = 1.0e6;  // m under the front bogie
	bool bSliding = false;
	bool bSanding = false;
	double SandTime = 0.0;          // s of sanding left in this burst
	double SandLeft = 600.0;        // s of sand in the boxes (a full set lasts a long day)
	void StartSanding();
	void UpdateCabSway(float DeltaSeconds);
	void UpdateWiper(float DeltaSeconds);
	void UpdateArcing(float DeltaSeconds);
	void UpdateCabScreens(float DeltaSeconds);
	FTransform CabHome;
	bool bCabHome = false;
	double CabRoll = 0.0;
	double CabPitch = 0.0;
	int32 LastJoint = 0;          // rail joint last passed
	double Knock = 0.0;           // the jolt of a joint under the cab, dying away
	double TrackRough = 1.0;      // how worn the track is here (1 = ordinary)
	double WspPhase = 0.0;        // wheel slide protection cycle
	double WspActive = 0.0;       // seconds it keeps working after the last slide
	double SecondAxleAt = -1.0;   // metres at which the bogie's second axle reaches the joint
	double CurveSign = 1.0;
	double LineVoltage = 600.0;
	int32 Passengers = 0;
	double LastSlideWarning = -100.0;
	double LastCurveWarning = -100.0;
	double LastJoltWarning = -100.0;
	double StandSince = 0.0;     // game time the tram last moved
	double LastDoorSensor = -100.0;
	bool bProfiled = false;
	UPROPERTY(Transient) TArray<TObjectPtr<class UTextRenderComponent>> DestinationSigns;
	double VigilanceTime = 0.0;  // seconds of driving without a sign of life from the driver
	UPROPERTY(Transient) TObjectPtr<USceneComponent> WiperPivot;   // on the cab module, in the plane of the windscreen
	double WiperPhase = 0.0;     // 0..1 through one sweep up and back
	double DropAge = 0.0;        // seconds since the wiper last cleared the glass
	UPROPERTY(Transient) TObjectPtr<class UPointLightComponent> ArcLight;   // pantograph arcing on an iced wire
	double ArcTime = 0.0;
	double RainMinutes = 0.0;    // how long it has been raining (the rails are washed clean after a while)
	double LastGreaseWarning = -1000.0;
	double EnergyUsedJ = 0.0;     // this shift, at the pantograph
	double EnergyFedBackJ = 0.0;
	double CurrentGrip = 0.3;     // adhesion the wheels have now (for the auto driver's braking plan)
	UPROPERTY(Transient) TObjectPtr<class UMaterialInstanceDynamic> RainDrops;
	static constexpr double WiperX = 324.0;          // cm in the cab module: just in front of the glass foot
	static constexpr double WiperParkDeg = 4.0;
	static constexpr double WiperSweepDeg = 95.0;
	float Controller = 0.0f; // -1 full service brake .. +1 full power
	bool bEmergency = false;
	bool bDoorsOpen = false;
	bool bStopServed = false;
	bool bAtLineEnd = false;
	bool bControllerDetent = false;   // controller paused at neutral until the key is released
	int32 NextStop = 0;
	int32 Score = 100;
	double SpeedingTime = 0.0;
	double LastSpeedWarning = -100.0;
	TArray<FTramMessage> Messages;

	static constexpr int32 NumModules = 7;          // the Flexity Zurich has seven
	static constexpr double ModuleLength = 600.0;   // cm, of the placeholder boxes only

	void PlaceOnTrack(int32 NewTrack, double NewDistance);
	void HandleInput(float DeltaSeconds);
	void UpdateMotion(float DeltaSeconds);
	void UpdateStops();
	void UpdateBody();
	void ToggleDoors();
	void AddMessage(const FString& Text, bool bWarning = false);
	void Penalise(int32 Points, const FString& Reason);
	double CurrentStopDistance() const;
	double TrackLength() const;
};
